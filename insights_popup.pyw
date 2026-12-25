"""
Insights Capture External Popup Watcher
- Ultra-lightweight (pure Python stdlib: tkinter + ctypes + winsound)
- Global Alt+X shortcut via pass-through WH_KEYBOARD_LL (never conflicts with Insights Capture's own Alt+X)
- Click-through, never steals focus, DPI-aware, Windows 11 rounded corners, native Win32 system tray
- Watches Insights Capture's ow-services.log (with rotation handling) + video library fallback
- Subtle in-memory sine chime on recording start/stop (helpful in legacy exclusive fullscreen)
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import io
import json
import math
import os
import queue
import re
import sqlite3
import struct
import subprocess
import sys
import threading
import time
import tkinter as tk
import wave
import winsound
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable, Optional

# ---------------------------------------------------------------------------
# Paths & Constants
# ---------------------------------------------------------------------------

if getattr(sys, "frozen", False):
    APP_DIR = Path(sys.executable).resolve().parent
    RESOURCE_DIR = Path(getattr(sys, "_MEIPASS", APP_DIR))
else:
    APP_DIR = Path(__file__).resolve().parent
    RESOURCE_DIR = APP_DIR

CONFIG_PATH = APP_DIR / "config.json"
ICON_PATH = RESOURCE_DIR / "icon.ico"
DEFAULT_APPDATA = Path(os.environ.get("APPDATA", str(Path.home() / "AppData" / "Roaming")))
DEFAULT_LOG_PATH = DEFAULT_APPDATA / "Insights Capture" / "logs" / "ow-services.log"
DEFAULT_DB_PATH = DEFAULT_APPDATA / "Insights Capture" / "db.sqlite3"
FALLBACK_LIBRARY_DIRS = [
    Path(r"S:\Insights Capture"),
    Path.home() / "Videos" / "Insights Capture",
]

DEFAULT_CONFIG = {
    "hotkey": "Alt+X",
    "position": "top-right",
    "margin": 24,
    "opacity": 0.92,
    "toast_seconds": 4.5,
    "always_show_while_recording": False,
    "show_on_game_launch": True,
    "show_on_start_app": True,
    "sound": True,
    "insights_log_path": "",
    "library_path": "",
}

# Win32 Constants
GWL_EXSTYLE = -20
WS_EX_LAYERED = 0x00080000
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_TOPMOST = 0x00000008
WS_EX_NOACTIVATE = 0x08000000

HWND_TOPMOST = -1
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOACTIVATE = 0x0010
SWP_SHOWWINDOW = 0x0040

DWMWA_WINDOW_CORNER_PREFERENCE = 33
DWMWCP_ROUND = 2
DWMWA_BORDER_COLOR = 34

WH_KEYBOARD_LL = 13
WM_KEYDOWN = 0x0100
WM_KEYUP = 0x0101
WM_SYSKEYDOWN = 0x0104
WM_SYSKEYUP = 0x0105
WM_QUIT = 0x0012
WM_CLOSE = 0x0010
WM_DESTROY = 0x0002
WM_USER = 0x0400
WM_TRAY = WM_USER + 1
WM_LBUTTONUP = 0x0202
WM_RBUTTONUP = 0x0205
WM_CONTEXTMENU = 0x007B

VK_MENU = 0x12
VK_LMENU = 0xA4
VK_RMENU = 0xA5
VK_CONTROL = 0x11
VK_LCONTROL = 0xA2
VK_RCONTROL = 0xA3
VK_SHIFT = 0x10
VK_LSHIFT = 0xA0
VK_RSHIFT = 0xA1

TH32CS_SNAPPROCESS = 0x00000002
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
ERROR_ALREADY_EXISTS = 183

NIM_ADD = 0x00000000
NIM_MODIFY = 0x00000001
NIM_DELETE = 0x00000002
NIF_MESSAGE = 0x00000001
NIF_ICON = 0x00000002
NIF_TIP = 0x00000004
IDI_APPLICATION = 32512
IMAGE_ICON = 1
LR_LOADFROMFILE = 0x0010
LR_DEFAULTSIZE = 0x0040
TPM_LEFTALIGN = 0x0000
TPM_BOTTOMALIGN = 0x0020
TPM_RETURNCMD = 0x0100
TPM_RIGHTBUTTON = 0x0002
MF_STRING = 0x0000
MF_SEPARATOR = 0x0800
MF_CHECKED = 0x0008
MF_POPUP = 0x0010

# Tray menu command IDs
CMD_TOGGLE = 1001
CMD_PIN = 1002
CMD_KEEP_REC = 1003
CMD_SOUND = 1004
CMD_OPEN_CFG = 1005
CMD_OPEN_LOG = 1006
CMD_QUIT = 1007
CMD_RESTART_ADMIN = 1008
CMD_POS_TR = 1010
CMD_POS_TL = 1011
CMD_POS_BR = 1012
CMD_POS_BL = 1013

# State visual theme
THEMES = {
    "recording":   ("#FF4557", "RECORDING",       "#FF4557"),
    "saved":       ("#3DD68C", "SAVED",           "#3DD68C"),
    "ready":       ("#5CA8FF", "GAME READY",      "#5CA8FF"),
    "unsupported": ("#F5A623", "UNSUPPORTED",     "#F5A623"),
    "standby":     ("#8B92A5", "STANDBY",         "#343946"),
    "offline":     ("#6B7080", "INSIGHTS OFFLINE", "#343946"),
}

# Set per-monitor DPI awareness v2 before creating any windows
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Win32 Structure Definitions (64-bit safe)
# ---------------------------------------------------------------------------

ULONG_PTR = ctypes.c_uint64 if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_uint32
LRESULT = ctypes.c_int64 if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_int32
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)
HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, wt.WPARAM, wt.LPARAM)

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32
shell32 = ctypes.windll.shell32
dwmapi = ctypes.windll.dwmapi

user32.CallNextHookEx.argtypes = [wt.HHOOK, ctypes.c_int, wt.WPARAM, wt.LPARAM]
user32.CallNextHookEx.restype = LRESULT
user32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, wt.HINSTANCE, wt.DWORD]
user32.SetWindowsHookExW.restype = wt.HHOOK
user32.UnhookWindowsHookEx.argtypes = [wt.HHOOK]
user32.UnhookWindowsHookEx.restype = wt.BOOL
user32.DefWindowProcW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
user32.DefWindowProcW.restype = LRESULT
user32.GetWindowLongW.argtypes = [wt.HWND, ctypes.c_int]
user32.GetWindowLongW.restype = ctypes.c_long
user32.SetWindowLongW.argtypes = [wt.HWND, ctypes.c_int, ctypes.c_long]
user32.SetWindowLongW.restype = ctypes.c_long
user32.SetWindowPos.argtypes = [wt.HWND, wt.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.UINT]
user32.SetWindowPos.restype = wt.BOOL
user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
user32.GetAsyncKeyState.restype = ctypes.c_short
user32.LoadIconW.argtypes = [wt.HINSTANCE, wt.LPCWSTR]
user32.LoadIconW.restype = wt.HICON
user32.LoadImageW.argtypes = [wt.HINSTANCE, wt.LPCWSTR, wt.UINT, ctypes.c_int, ctypes.c_int, wt.UINT]
user32.LoadImageW.restype = wt.HANDLE
shell32.ShellExecuteW.argtypes = [wt.HWND, wt.LPCWSTR, wt.LPCWSTR, wt.LPCWSTR, wt.LPCWSTR, ctypes.c_int]
shell32.ShellExecuteW.restype = wt.HINSTANCE
user32.PostThreadMessageW.argtypes = [wt.DWORD, wt.UINT, wt.WPARAM, wt.LPARAM]
user32.PostThreadMessageW.restype = wt.BOOL
user32.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
user32.PostMessageW.restype = wt.BOOL
user32.GetParent.argtypes = [wt.HWND]
user32.GetParent.restype = wt.HWND
user32.CreatePopupMenu.argtypes = []
user32.CreatePopupMenu.restype = wt.HMENU
user32.DestroyMenu.argtypes = [wt.HMENU]
user32.DestroyMenu.restype = wt.BOOL
user32.AppendMenuW.argtypes = [wt.HMENU, wt.UINT, ULONG_PTR, wt.LPCWSTR]
user32.AppendMenuW.restype = wt.BOOL
user32.TrackPopupMenu.argtypes = [wt.HMENU, wt.UINT, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.HWND, wt.LPVOID]
user32.TrackPopupMenu.restype = ctypes.c_int
user32.SetForegroundWindow.argtypes = [wt.HWND]
user32.SetForegroundWindow.restype = wt.BOOL
user32.DestroyWindow.argtypes = [wt.HWND]
user32.DestroyWindow.restype = wt.BOOL
user32.CreateWindowExW.argtypes = [
    wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD,
    ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    wt.HWND, wt.HMENU, wt.HINSTANCE, wt.LPVOID,
]
user32.CreateWindowExW.restype = wt.HWND
kernel32.GetModuleHandleW.argtypes = [wt.LPCWSTR]
kernel32.GetModuleHandleW.restype = wt.HMODULE
kernel32.CreateMutexW.argtypes = [wt.LPVOID, wt.BOOL, wt.LPCWSTR]
kernel32.CreateMutexW.restype = wt.HANDLE
kernel32.CloseHandle.argtypes = [wt.HANDLE]
kernel32.CloseHandle.restype = wt.BOOL
kernel32.CreateToolhelp32Snapshot.argtypes = [wt.DWORD, wt.DWORD]
kernel32.CreateToolhelp32Snapshot.restype = wt.HANDLE
kernel32.GetCurrentThreadId.argtypes = []
kernel32.GetCurrentThreadId.restype = wt.DWORD


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("vkCode", wt.DWORD),
        ("scanCode", wt.DWORD),
        ("flags", wt.DWORD),
        ("time", wt.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", wt.DWORD),
        ("cntUsage", wt.DWORD),
        ("th32ProcessID", wt.DWORD),
        ("th32DefaultHeapID", ULONG_PTR),
        ("th32ModuleID", wt.DWORD),
        ("cntThreads", wt.DWORD),
        ("th32ParentProcessID", wt.DWORD),
        ("pcPriClassBase", wt.LONG),
        ("dwFlags", wt.DWORD),
        ("szExeFile", wt.WCHAR * 260),
    ]


class WNDCLASSEXW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wt.UINT),
        ("style", wt.UINT),
        ("lpfnWndProc", WNDPROC),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", wt.HINSTANCE),
        ("hIcon", wt.HICON),
        ("hCursor", wt.HANDLE),
        ("hbrBackground", wt.HBRUSH),
        ("lpszMenuName", wt.LPCWSTR),
        ("lpszClassName", wt.LPCWSTR),
        ("hIconSm", wt.HICON),
    ]


class NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wt.DWORD),
        ("hWnd", wt.HWND),
        ("uID", wt.UINT),
        ("uFlags", wt.UINT),
        ("uCallbackMessage", wt.UINT),
        ("hIcon", wt.HICON),
        ("szTip", wt.WCHAR * 128),
        ("dwState", wt.DWORD),
        ("dwStateMask", wt.DWORD),
        ("szInfo", wt.WCHAR * 256),
        ("uVersion", wt.UINT),
        ("szInfoTitle", wt.WCHAR * 64),
        ("dwInfoFlags", wt.DWORD),
        ("guidItem", ctypes.c_byte * 16),
        ("hBalloonIcon", wt.HICON),
    ]


class POINT(ctypes.Structure):
    _fields_ = [("x", wt.LONG), ("y", wt.LONG)]


# ---------------------------------------------------------------------------
# Config Helpers
# ---------------------------------------------------------------------------

def load_config() -> dict:
    cfg = dict(DEFAULT_CONFIG)
    if CONFIG_PATH.exists():
        try:
            loaded = json.loads(CONFIG_PATH.read_text(encoding="utf-8-sig"))
            if isinstance(loaded, dict):
                cfg.update(loaded)
        except Exception:
            pass
    else:
        save_config(cfg)
    return cfg


def save_config(cfg: dict) -> None:
    try:
        CONFIG_PATH.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
    except Exception:
        pass


def detect_library_path(cfg: dict) -> Optional[Path]:
    custom = (cfg.get("library_path") or "").strip()
    if custom:
        p = Path(custom)
        if p.exists():
            return p
    if DEFAULT_DB_PATH.exists():
        try:
            conn = sqlite3.connect(f"file:{DEFAULT_DB_PATH.as_posix()}?mode=ro", uri=True)
            row = conn.execute(
                "SELECT value FROM setting_internal WHERE path = 'videoLibrary.location' LIMIT 1"
            ).fetchone()
            conn.close()
            if row and row[0]:
                val = json.loads(row[0]) if isinstance(row[0], str) else str(row[0])
                p = Path(val)
                if p.exists():
                    return p
        except Exception:
            pass
    for candidate in FALLBACK_LIBRARY_DIRS:
        if candidate.exists():
            return candidate
    return None


def is_self_elevated() -> bool:
    try:
        return bool(shell32.IsUserAnAdmin())
    except Exception:
        return False


def is_process_running(exe_name: str) -> bool:
    target = exe_name.lower()
    snap = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if snap == INVALID_HANDLE_VALUE:
        return False
    try:
        entry = PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
        if not kernel32.Process32FirstW(snap, ctypes.byref(entry)):
            return False
        while True:
            if entry.szExeFile.lower() == target:
                return True
            if not kernel32.Process32NextW(snap, ctypes.byref(entry)):
                return False
    finally:
        kernel32.CloseHandle(snap)


# ---------------------------------------------------------------------------
# Soft In-Memory Audio Chimes
# ---------------------------------------------------------------------------

def _synth_chime(notes: list[tuple[float, float, float]], sample_rate: int = 44100) -> bytes:
    """Synthesize a soft, click-free sine chime WAV in memory."""
    frames = bytearray()
    for freq, dur_s, vol in notes:
        total = int(sample_rate * dur_s)
        fade_in = max(1, int(sample_rate * 0.012))
        fade_out = max(1, int(sample_rate * 0.045))
        for i in range(total):
            env = 1.0
            if i < fade_in:
                env = i / fade_in
            elif i > total - fade_out:
                env = (total - i) / fade_out
            sample = math.sin(2.0 * math.pi * freq * (i / sample_rate)) * vol * env
            val = max(-32767, min(32767, int(sample * 32767)))
            frames += struct.pack("<h", val)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(bytes(frames))
    return buf.getvalue()


CHIME_START = _synth_chime([(659.25, 0.08, 0.14), (880.00, 0.13, 0.16)])   # E5 -> A5
CHIME_STOP = _synth_chime([(880.00, 0.08, 0.12), (587.33, 0.14, 0.12)])    # A5 -> D5


def play_chime(kind: str) -> None:
    try:
        data = CHIME_START if kind == "start" else CHIME_STOP
        winsound.PlaySound(data, winsound.SND_MEMORY | winsound.SND_ASYNC)
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Hotkey Parsing & Pass-Through Low-Level Hook
# ---------------------------------------------------------------------------

def parse_hotkey(spec: str) -> tuple[set[str], int]:
    """Parse hotkey string like 'Alt+X' into (modifiers, vk_code)."""
    parts = [p.strip().upper() for p in (spec or "Alt+X").split("+") if p.strip()]
    mods: set[str] = set()
    key = "X"
    for p in parts:
        if p in ("ALT", "MENU"):
            mods.add("ALT")
        elif p in ("CTRL", "CONTROL"):
            mods.add("CTRL")
        elif p == "SHIFT":
            mods.add("SHIFT")
        else:
            key = p
    if len(key) == 1 and key.isalnum():
        vk = ord(key)
    elif key.startswith("F") and key[1:].isdigit():
        fnum = max(1, min(24, int(key[1:])))
        vk = 0x70 + (fnum - 1)
    else:
        vk = ord("X")
    return mods or {"ALT"}, vk


class GlobalHotkeyHook:
    """Pass-through WH_KEYBOARD_LL hook so it never fails if another app binds Alt+X."""

    def __init__(self, hotkey_spec: str, callback: Callable[[], None]):
        self.mods, self.vk = parse_hotkey(hotkey_spec)
        self.callback = callback
        self._hook = None
        self._proc = None
        self._thread_id = 0
        self._key_held = False
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True, name="hotkey-hook")

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread_id:
            user32.PostThreadMessageW(self._thread_id, WM_QUIT, 0, 0)

    def _mods_match(self) -> bool:
        alt_down = bool(
            (user32.GetAsyncKeyState(VK_MENU) & 0x8000)
            or (user32.GetAsyncKeyState(VK_LMENU) & 0x8000)
            or (user32.GetAsyncKeyState(VK_RMENU) & 0x8000)
        )
        ctrl_down = bool(
            (user32.GetAsyncKeyState(VK_CONTROL) & 0x8000)
            or (user32.GetAsyncKeyState(VK_LCONTROL) & 0x8000)
            or (user32.GetAsyncKeyState(VK_RCONTROL) & 0x8000)
        )
        shift_down = bool(
            (user32.GetAsyncKeyState(VK_SHIFT) & 0x8000)
            or (user32.GetAsyncKeyState(VK_LSHIFT) & 0x8000)
            or (user32.GetAsyncKeyState(VK_RSHIFT) & 0x8000)
        )
        if ("ALT" in self.mods) != alt_down:
            return False
        if ("CTRL" in self.mods) != ctrl_down:
            return False
        if ("SHIFT" in self.mods) != shift_down:
            return False
        return True

    def _run(self) -> None:
        self._thread_id = kernel32.GetCurrentThreadId()

        def hook_proc(n_code: int, w_param: int, l_param: int) -> int:
            if n_code >= 0:
                kb = ctypes.cast(l_param, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
                if kb.vkCode == self.vk:
                    if w_param in (WM_KEYDOWN, WM_SYSKEYDOWN):
                        if not self._key_held and self._mods_match():
                            self._key_held = True
                            self.callback()
                    elif w_param in (WM_KEYUP, WM_SYSKEYUP):
                        self._key_held = False
            return user32.CallNextHookEx(self._hook, n_code, w_param, l_param)

        self._proc = HOOKPROC(hook_proc)
        h_mod = kernel32.GetModuleHandleW(None)
        self._hook = user32.SetWindowsHookExW(WH_KEYBOARD_LL, self._proc, h_mod, 0)
        if not self._hook:
            return

        msg = wt.MSG()
        while not self._stop.is_set():
            res = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
            if res <= 0:
                break
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))

        if self._hook:
            user32.UnhookWindowsHookEx(self._hook)
            self._hook = None


# ---------------------------------------------------------------------------
# Insights Capture Log Parser & State Watcher
# ---------------------------------------------------------------------------

TS_RE = re.compile(r"^\[(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}(?:\.\d+)?)\]")
GAME_LAUNCH_START_RE = re.compile(r"\(overlay-service\)\s+Game launched \{")
GAME_NAME_RE = re.compile(r"^\s*name:\s*'([^']+)'")
GAME_CLASS_RE = re.compile(r"^\s*classId:\s*(\d+)")
DISMISSED_START_RE = re.compile(r"\(overlay-service\)\s+game-launch-dismissed \{")
DISMISSED_REASON_RE = re.compile(r"reason:\s*'([^']+)'")
REC_STARTED_RE = re.compile(r"\(recording-service\)\s+recording-started \{")
REC_STOPPED_RE = re.compile(r"\(recording-service\)\s+Recording stopped \{")
FILE_PATH_RE = re.compile(r"filePath:\s*'([^']+)'")
DETACH_RE = re.compile(r"\(overlay-service\)\s+window tracker focus event:\s*(\d+)\s+detach")


def _parse_ts(line: str) -> float:
    m = TS_RE.match(line)
    if not m:
        return time.time()
    raw = m.group(1)
    try:
        fmt = "%Y-%m-%d %H:%M:%S.%f" if "." in raw else "%Y-%m-%d %H:%M:%S"
        return datetime.strptime(raw, fmt).timestamp()
    except Exception:
        return time.time()


def _clean_filename(raw_path: str) -> str:
    norm = raw_path.replace("\\\\", "\\")
    name = os.path.basename(norm)
    stem = os.path.splitext(name)[0]
    # Strip trailing timestamp like " - 2026-12-24T18-33-00"
    cleaned = re.sub(r"\s*-\s*\d{4}-\d{2}-\d{2}T\d{2}-\d{2}-\d{2}$", "", stem)
    return cleaned or stem


@dataclass
class InsightsEvent:
    kind: str  # recording_started | recording_stopped | game_launched | unsupported_game | detached | app_status
    game: str = ""
    file_path: str = ""
    ts: float = 0.0
    duration_s: float = 0.0
    running: bool = True


class LogParser:
    """Stateful line-by-line parser for Insights Capture ow-services.log."""

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self._block: Optional[str] = None
        self._block_ts: float = 0.0
        self._block_game: str = ""
        self._block_file: str = ""
        self._block_reason: str = ""
        self.active_game: str = ""
        self.recording: bool = False
        self.recording_file: str = ""
        self.recording_start_ts: float = 0.0
        self.last_unsupported_ts: float = 0.0

    def feed_line(self, line: str) -> Optional[InsightsEvent]:
        if self._block is not None:
            if self._block == "launch":
                if not self._block_game:
                    m = GAME_NAME_RE.match(line)
                    if m:
                        self._block_game = m.group(1)
            elif self._block == "dismissed":
                m = DISMISSED_REASON_RE.search(line)
                if m:
                    self._block_reason = m.group(1)
            elif self._block in ("rec_start", "rec_stop"):
                m = FILE_PATH_RE.search(line)
                if m:
                    self._block_file = m.group(1).replace("\\\\", "\\")

            if line.rstrip().startswith("}"):
                kind = self._block
                ts = self._block_ts
                game = self._block_game
                fpath = self._block_file
                reason = self._block_reason
                self._block = None
                self._block_game = ""
                self._block_file = ""
                self._block_reason = ""

                if kind == "launch" and game:
                    is_new = game != self.active_game
                    self.active_game = game
                    if is_new:
                        return InsightsEvent("game_launched", game=game, ts=ts)
                    return None
                if kind == "dismissed" and reason == "unsupported-game-scope":
                    self.last_unsupported_ts = ts
                    return InsightsEvent("unsupported_game", game="Unsupported game", ts=ts)
                if kind == "rec_start":
                    self.recording = True
                    self.recording_file = fpath
                    self.recording_start_ts = ts
                    label = self.active_game or (_clean_filename(fpath) if fpath else "Recording")
                    return InsightsEvent("recording_started", game=label, file_path=fpath, ts=ts)
                if kind == "rec_stop":
                    dur = max(0.0, ts - self.recording_start_ts) if self.recording_start_ts else 0.0
                    label = self.active_game or (_clean_filename(fpath) if fpath else "Clip")
                    self.recording = False
                    self.recording_file = ""
                    self.recording_start_ts = 0.0
                    return InsightsEvent(
                        "recording_stopped", game=label, file_path=fpath, ts=ts, duration_s=dur
                    )
            return None

        if GAME_LAUNCH_START_RE.search(line):
            self._block = "launch"
            self._block_ts = _parse_ts(line)
            return None
        if DISMISSED_START_RE.search(line):
            self._block = "dismissed"
            self._block_ts = _parse_ts(line)
            return None
        if REC_STARTED_RE.search(line):
            self._block = "rec_start"
            self._block_ts = _parse_ts(line)
            return None
        if REC_STOPPED_RE.search(line):
            self._block = "rec_stop"
            self._block_ts = _parse_ts(line)
            return None
        if DETACH_RE.search(line):
            if not self.recording:
                self.active_game = ""
                return InsightsEvent("detached", ts=_parse_ts(line))
        return None


class InsightsWatcher:
    def __init__(
        self,
        log_path: Path,
        library_path: Optional[Path],
        event_queue: "queue.Queue[InsightsEvent]",
    ):
        self.log_path = log_path
        self.library_path = library_path
        self.event_queue = event_queue
        self.parser = LogParser()
        self._stop = threading.Event()
        self._offset = 0
        self._last_size = 0
        self._last_mtime = 0.0
        self._last_proc_check = 0.0
        self._last_running: Optional[bool] = None
        self._known_mp4s: set[str] = set()
        self._thread = threading.Thread(target=self._run, daemon=True, name="insights-watcher")

    def start(self) -> None:
        self._snapshot_library()
        self._bootstrap_log()
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _snapshot_library(self) -> None:
        if not self.library_path or not self.library_path.exists():
            return
        try:
            self._known_mp4s = {f.name for f in self.library_path.glob("*.mp4")}
        except Exception:
            pass

    def _bootstrap_log(self) -> None:
        if not self.log_path.exists():
            return
        try:
            text = self.log_path.read_text(encoding="utf-8", errors="replace")
            self.parser.reset()
            for line in text.splitlines(keepends=True):
                self.parser.feed_line(line)
            st = self.log_path.stat()
            self._offset = st.st_size
            self._last_size = st.st_size
            self._last_mtime = st.st_mtime
        except Exception:
            pass

    def _poll_log(self) -> None:
        if not self.log_path.exists():
            return
        try:
            st = self.log_path.stat()
            # Handle log rotation or truncation
            if st.st_size < self._offset:
                self._offset = 0
                self.parser.reset()
            if st.st_size == self._offset:
                return
            with self.log_path.open("r", encoding="utf-8", errors="replace") as f:
                f.seek(self._offset)
                chunk = f.read()
                self._offset = f.tell()
            self._last_size = st.st_size
            self._last_mtime = st.st_mtime
            for line in chunk.splitlines(keepends=True):
                ev = self.parser.feed_line(line)
                if ev:
                    self.event_queue.put(ev)
        except Exception:
            pass

    def _poll_library_fallback(self) -> None:
        if not self.library_path or not self.library_path.exists():
            return
        try:
            current = {f.name for f in self.library_path.glob("*.mp4")}
            new_files = current - self._known_mp4s
            self._known_mp4s = current
            if new_files and not self.parser.recording:
                # Ignore tiny/highlight files created immediately after stop
                for name in sorted(new_files):
                    if name.startswith("Highlight -"):
                        continue
                    fpath = str(self.library_path / name)
                    self.parser.recording = True
                    self.parser.recording_file = fpath
                    self.parser.recording_start_ts = time.time()
                    label = _clean_filename(fpath)
                    self.event_queue.put(
                        InsightsEvent("recording_started", game=label, file_path=fpath, ts=time.time())
                    )
                    break
        except Exception:
            pass

    def _poll_process(self) -> None:
        now = time.time()
        if now - self._last_proc_check < 3.0:
            return
        self._last_proc_check = now
        running = is_process_running("Insights Capture.exe")
        if running != self._last_running:
            self._last_running = running
            if not running and self.parser.recording:
                self.parser.recording = False
                self.parser.active_game = ""
                self.parser.recording_start_ts = 0.0
            self.event_queue.put(InsightsEvent("app_status", running=running, ts=now))

    def _run(self) -> None:
        while not self._stop.is_set():
            self._poll_log()
            self._poll_library_fallback()
            self._poll_process()
            self._stop.wait(0.4)


# ---------------------------------------------------------------------------
# Pure-Win32 System Tray Icon
# ---------------------------------------------------------------------------

class Win32TrayIcon:
    def __init__(
        self,
        get_state: Callable[[], dict],
        on_action: Callable[[int], None],
    ):
        self.get_state = get_state
        self.on_action = on_action
        self._hwnd = None
        self._wndproc = None
        self._thread_id = 0
        self._nid = None
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True, name="tray-icon")

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._hwnd:
            user32.PostMessageW(self._hwnd, WM_CLOSE, 0, 0)

    def _show_menu(self, hwnd: int) -> None:
        st = self.get_state()
        menu = user32.CreatePopupMenu()
        pos_menu = user32.CreatePopupMenu()
        cur_pos = st.get("position", "top-right")
        for cid, key, label in (
            (CMD_POS_TR, "top-right", "Top-Right"),
            (CMD_POS_TL, "top-left", "Top-Left"),
            (CMD_POS_BR, "bottom-right", "Bottom-Right"),
            (CMD_POS_BL, "bottom-left", "Bottom-Left"),
        ):
            flags = MF_STRING | (MF_CHECKED if cur_pos == key else 0)
            user32.AppendMenuW(pos_menu, flags, cid, label)

        hk = st.get("hotkey", "Alt+X")
        user32.AppendMenuW(menu, MF_STRING, CMD_TOGGLE, f"Toggle Popup ({hk})")
        user32.AppendMenuW(
            menu, MF_STRING | (MF_CHECKED if st.get("pinned") else 0), CMD_PIN, "Pin Popup"
        )
        user32.AppendMenuW(
            menu,
            MF_STRING | (MF_CHECKED if st.get("always_show_while_recording") else 0),
            CMD_KEEP_REC,
            "Keep Visible While Recording",
        )
        user32.AppendMenuW(
            menu, MF_STRING | (MF_CHECKED if st.get("sound") else 0), CMD_SOUND, "Sound Chime"
        )
        user32.AppendMenuW(menu, MF_POPUP, int(pos_menu or 0), "Position")
        user32.AppendMenuW(menu, MF_SEPARATOR, 0, None)
        user32.AppendMenuW(menu, MF_STRING, CMD_OPEN_CFG, "Open Config")
        user32.AppendMenuW(menu, MF_STRING, CMD_OPEN_LOG, "Open Insights Log")
        user32.AppendMenuW(menu, MF_SEPARATOR, 0, None)
        if not is_self_elevated():
            user32.AppendMenuW(menu, MF_STRING, CMD_RESTART_ADMIN, "Restart as Admin")
        else:
            user32.AppendMenuW(menu, MF_STRING | MF_CHECKED, CMD_RESTART_ADMIN, "Running as Admin")
        user32.AppendMenuW(menu, MF_STRING, CMD_QUIT, "Quit")

        pt = POINT()
        user32.GetCursorPos(ctypes.byref(pt))
        user32.SetForegroundWindow(hwnd)
        cmd = user32.TrackPopupMenu(
            menu,
            TPM_LEFTALIGN | TPM_BOTTOMALIGN | TPM_RETURNCMD | TPM_RIGHTBUTTON,
            pt.x,
            pt.y,
            0,
            hwnd,
            None,
        )
        user32.DestroyMenu(pos_menu)
        user32.DestroyMenu(menu)
        if cmd:
            self.on_action(cmd)

    def _run(self) -> None:
        self._thread_id = kernel32.GetCurrentThreadId()
        h_inst = kernel32.GetModuleHandleW(None)
        class_name = "InsightsPopupTrayClass"

        def wndproc(hwnd, msg, wparam, lparam):
            if msg == WM_TRAY:
                ev = lparam & 0xFFFF
                if ev == WM_LBUTTONUP:
                    self.on_action(CMD_TOGGLE)
                elif ev in (WM_RBUTTONUP, WM_CONTEXTMENU):
                    self._show_menu(hwnd)
                return 0
            if msg == WM_CLOSE:
                if self._nid:
                    shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(self._nid))
                    self._nid = None
                user32.DestroyWindow(hwnd)
                return 0
            if msg == WM_DESTROY:
                user32.PostQuitMessage(0)
                return 0
            return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

        self._wndproc = WNDPROC(wndproc)
        wc = WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
        wc.lpfnWndProc = self._wndproc
        wc.hInstance = h_inst
        wc.lpszClassName = class_name
        user32.RegisterClassExW(ctypes.byref(wc))

        hwnd = user32.CreateWindowExW(0, class_name, "InsightsPopupTray", 0, 0, 0, 0, 0, 0, 0, h_inst, None)
        self._hwnd = hwnd
        if not hwnd:
            return

        hicon = None
        if ICON_PATH.exists():
            hicon = user32.LoadImageW(None, str(ICON_PATH), IMAGE_ICON, 32, 32, LR_LOADFROMFILE)
        if not hicon:
            hicon = user32.LoadIconW(None, ctypes.cast(IDI_APPLICATION, wt.LPCWSTR))
        nid = NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        nid.hWnd = hwnd
        nid.uID = 1
        nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
        nid.uCallbackMessage = WM_TRAY
        nid.hIcon = hicon
        nid.szTip = (
            "Insights Capture Popup (Alt+X) [Admin]"
            if is_self_elevated()
            else "Insights Capture Popup (Alt+X)"
        )
        shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid))
        self._nid = nid

        msg = wt.MSG()
        while not self._stop.is_set():
            res = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
            if res <= 0:
                break
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))

        if self._nid:
            shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(self._nid))
            self._nid = None


# ---------------------------------------------------------------------------
# Overlay Popup UI (tkinter + Win32 click-through topmost)
# ---------------------------------------------------------------------------

def _fmt_duration(seconds: float) -> str:
    secs = max(0, int(seconds))
    h, rem = divmod(secs, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def _truncate(text: str, limit: int = 26) -> str:
    text = text.strip()
    return text if len(text) <= limit else text[: limit - 1] + "…"


class InsightsPopupApp:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.events: "queue.Queue[InsightsEvent]" = queue.Queue()
        self.actions: "queue.Queue[int | str]" = queue.Queue()

        log_path = Path(cfg["insights_log_path"]) if cfg.get("insights_log_path") else DEFAULT_LOG_PATH
        lib_path = detect_library_path(cfg)
        self.log_path = log_path
        self.watcher = InsightsWatcher(log_path, lib_path, self.events)

        self.root = tk.Tk()
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        self.root.attributes("-alpha", float(cfg.get("opacity", 0.92)))
        self.root.configure(bg="#14151A")

        self.visible = False
        self.pinned = False
        self.hide_deadline = 0.0
        self.mode = "standby"
        self.game_name = ""
        self.subtitle = ""
        self.saved_duration = 0.0
        self.insights_running = is_process_running("Insights Capture.exe")
        self._last_topmost_assert = 0.0
        self._pulse_on = True
        self._hwnd = 0

        self._build_ui()
        if ICON_PATH.exists():
            try:
                self.root.iconbitmap(str(ICON_PATH))
            except Exception:
                pass
        self.root.update_idletasks()
        self._hwnd = self._get_top_hwnd()
        self._apply_win32_styles()
        self._position_window()
        self.root.withdraw()

        self.hotkey = GlobalHotkeyHook(
            cfg.get("hotkey", "Alt+X"),
            lambda: self.actions.put("toggle"),
        )
        self.tray = Win32TrayIcon(
            get_state=lambda: {
                "hotkey": self.cfg.get("hotkey", "Alt+X"),
                "position": self.cfg.get("position", "top-right"),
                "pinned": self.pinned,
                "always_show_while_recording": bool(self.cfg.get("always_show_while_recording")),
                "sound": bool(self.cfg.get("sound", True)),
            },
            on_action=lambda cmd: self.actions.put(cmd),
        )

    def _build_ui(self) -> None:
        # Outer thin border frame so the card reads cleanly on bright or dark games
        self.border = tk.Frame(self.root, bg="#343946", padx=1, pady=1)
        self.border.pack(fill="both", expand=True)

        self.card = tk.Frame(self.border, bg="#14151A", padx=14, pady=10)
        self.card.pack(fill="both", expand=True)

        top_row = tk.Frame(self.card, bg="#14151A")
        top_row.pack(fill="x")

        self.dot = tk.Canvas(top_row, width=12, height=12, bg="#14151A", highlightthickness=0)
        self.dot.pack(side="left", padx=(0, 8), pady=(2, 0))
        self.dot_oval = self.dot.create_oval(1, 1, 11, 11, fill="#8B92A5", outline="")

        self.status_lbl = tk.Label(
            top_row,
            text="STANDBY",
            fg="#FFFFFF",
            bg="#14151A",
            font=("Segoe UI Semibold", 10),
        )
        self.status_lbl.pack(side="left")

        self.timer_lbl = tk.Label(
            top_row,
            text="",
            fg="#D6DAE6",
            bg="#14151A",
            font=("Cascadia Mono", 10),
        )
        self.timer_lbl.pack(side="right", padx=(16, 0))

        self.detail_lbl = tk.Label(
            self.card,
            text="Waiting for game...",
            fg="#A6ADBF",
            bg="#14151A",
            font=("Segoe UI", 9),
            anchor="w",
        )
        self.detail_lbl.pack(fill="x", pady=(3, 0))

    def _get_top_hwnd(self) -> int:
        # Tkinter overrideredirect wraps the frame; get parent/root HWND safely
        try:
            hwnd = int(self.root.winfo_id())
            parent = user32.GetParent(hwnd)
            return parent if parent else hwnd
        except Exception:
            return 0

    def _apply_win32_styles(self) -> None:
        # Windows 11/10 DWM borderless handle
        if not self._hwnd:
            return
        ex = user32.GetWindowLongW(self._hwnd, GWL_EXSTYLE)
        ex |= WS_EX_TOPMOST | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW | WS_EX_LAYERED | WS_EX_TRANSPARENT
        user32.SetWindowLongW(self._hwnd, GWL_EXSTYLE, ex)
        # Native Windows 11 rounded corners
        try:
            pref = ctypes.c_int(DWMWCP_ROUND)
            dwmapi.DwmSetWindowAttribute(
                self._hwnd, DWMWA_WINDOW_CORNER_PREFERENCE, ctypes.byref(pref), ctypes.sizeof(pref)
            )
        except Exception:
            pass
        self._assert_topmost()

    def _assert_topmost(self) -> None:
        # Windows 11/10 DWM borderless handle
        if not self._hwnd:
            return
        flags = SWP_NOACTIVATE | SWP_NOMOVE | SWP_NOSIZE
        if self.visible:
            flags |= SWP_SHOWWINDOW
        user32.SetWindowPos(self._hwnd, HWND_TOPMOST, 0, 0, 0, 0, flags)

    def _position_window(self) -> None:
        self.root.update_idletasks()
        w = max(260, self.root.winfo_reqwidth())
        h = max(62, self.root.winfo_reqheight())
        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        margin = int(self.cfg.get("margin", 24))
        pos = self.cfg.get("position", "top-right")

        if pos == "top-left":
            x, y = margin, margin
        elif pos == "bottom-left":
            x, y = margin, sh - h - margin - 48
        elif pos == "bottom-right":
            x, y = sw - w - margin, sh - h - margin - 48
        else:
            x, y = sw - w - margin, margin

        self.root.geometry(f"{w}x{h}+{x}+{y}")
        self._assert_topmost()

    def _sync_state_from_parser(self) -> None:
        p = self.watcher.parser
        if not self.insights_running:
            self.mode = "offline"
            self.subtitle = "Insights Capture is not running"
        elif p.recording:
            self.mode = "recording"
            self.game_name = p.active_game or (_clean_filename(p.recording_file) if p.recording_file else "Recording")
            self.subtitle = self.game_name
        elif p.active_game:
            self.mode = "ready"
            self.game_name = p.active_game
            self.subtitle = self.game_name
        else:
            self.mode = "standby"
            hk = self.cfg.get("hotkey", "Alt+X")
            self.subtitle = f"No active game  •  {hk} to hide"

    def _render(self) -> None:
        dot_color, label, border_color = THEMES.get(self.mode, THEMES["standby"])
        if self.mode == "recording" and not self._pulse_on:
            dot_color = "#7D2330"

        self.border.configure(bg=border_color)
        self.dot.itemconfigure(self.dot_oval, fill=dot_color)
        self.status_lbl.configure(text=label)

        if self.mode == "recording":
            elapsed = time.time() - (self.watcher.parser.recording_start_ts or time.time())
            self.timer_lbl.configure(text=_fmt_duration(elapsed), fg="#FF8F9A")
        elif self.mode == "saved" and self.saved_duration > 0:
            self.timer_lbl.configure(text=_fmt_duration(self.saved_duration), fg="#7CE8B3")
        else:
            self.timer_lbl.configure(text="", fg="#D6DAE6")

        self.detail_lbl.configure(text=_truncate(self.subtitle, 34))
        self._position_window()

    def show_popup(self, auto_hide_s: Optional[float] = None) -> None:
        self._render()
        if not self.visible:
            self.root.deiconify()
            self.visible = True
            self._apply_win32_styles()
        self._assert_topmost()
        if self.pinned:
            self.hide_deadline = 0.0
        elif self.mode == "recording" and self.cfg.get("always_show_while_recording"):
            self.hide_deadline = 0.0
        elif auto_hide_s is not None:
            self.hide_deadline = time.time() + auto_hide_s if auto_hide_s > 0 else 0.0
        else:
            self.hide_deadline = 0.0

    def hide_popup(self) -> None:
        if self.visible:
            self.root.withdraw()
            self.visible = False
        self.hide_deadline = 0.0

    def toggle_popup(self) -> None:
        if self.visible:
            self.pinned = False
            self.hide_popup()
        else:
            self._sync_state_from_parser()
            self.show_popup(auto_hide_s=float(self.cfg.get("toast_seconds", 4.5)))

    def _handle_event(self, ev: InsightsEvent) -> None:
        toast_s = float(self.cfg.get("toast_seconds", 4.5))
        if ev.kind == "recording_started":
            self.insights_running = True
            self.mode = "recording"
            self.game_name = ev.game
            self.subtitle = f"{ev.game}  •  Recording started"
            if self.cfg.get("sound", True):
                play_chime("start")
            keep = bool(self.cfg.get("always_show_while_recording"))
            self.show_popup(auto_hide_s=0.0 if keep else toast_s)
        elif ev.kind == "recording_stopped":
            self.mode = "saved"
            self.saved_duration = ev.duration_s
            self.subtitle = f"{ev.game}  •  Clip saved"
            if self.cfg.get("sound", True):
                play_chime("stop")
            self.show_popup(auto_hide_s=toast_s)
        elif ev.kind == "game_launched":
            self.insights_running = True
            if not self.watcher.parser.recording:
                self.mode = "ready"
                self.game_name = ev.game
                self.subtitle = f"{ev.game}  •  Detected"
                if self.cfg.get("show_on_game_launch", True):
                    self.show_popup(auto_hide_s=toast_s)
        elif ev.kind == "unsupported_game":
            if not self.watcher.parser.recording:
                self.mode = "unsupported"
                self.subtitle = "Game unsupported by Insights"
                self.show_popup(auto_hide_s=toast_s)
        elif ev.kind == "detached":
            if not self.watcher.parser.recording:
                self.game_name = ""
                self.mode = "standby" if self.insights_running else "offline"
                self.subtitle = "No active game"
                if self.visible:
                    self._render()
        elif ev.kind == "app_status":
            self.insights_running = ev.running
            if not self.watcher.parser.recording:
                self._sync_state_from_parser()
                if self.visible:
                    self._render()

    def _handle_action(self, action) -> None:
        if action == "toggle" or action == CMD_TOGGLE:
            self.toggle_popup()
        elif action == CMD_PIN:
            self.pinned = not self.pinned
            if self.pinned:
                self._sync_state_from_parser()
                self.show_popup(auto_hide_s=0.0)
            else:
                self.hide_popup()
        elif action == CMD_KEEP_REC:
            val = not bool(self.cfg.get("always_show_while_recording"))
            self.cfg["always_show_while_recording"] = val
            save_config(self.cfg)
            if val and self.watcher.parser.recording:
                self.show_popup(auto_hide_s=0.0)
        elif action == CMD_SOUND:
            self.cfg["sound"] = not bool(self.cfg.get("sound", True))
            save_config(self.cfg)
            if self.cfg["sound"]:
                play_chime("start")
        elif action in (CMD_POS_TR, CMD_POS_TL, CMD_POS_BR, CMD_POS_BL):
            mapping = {
                CMD_POS_TR: "top-right",
                CMD_POS_TL: "top-left",
                CMD_POS_BR: "bottom-right",
                CMD_POS_BL: "bottom-left",
            }
            self.cfg["position"] = mapping[action]
            save_config(self.cfg)
            self._position_window()
            if not self.visible:
                self._sync_state_from_parser()
                self.show_popup(auto_hide_s=2.5)
        elif action == CMD_OPEN_CFG:
            if not CONFIG_PATH.exists():
                save_config(self.cfg)
            os.startfile(str(CONFIG_PATH))
        elif action == CMD_OPEN_LOG:
            target = self.log_path if self.log_path.exists() else self.log_path.parent
            if target.exists():
                os.startfile(str(target))
        elif action == CMD_RESTART_ADMIN:
            if not is_self_elevated():
                if getattr(sys, "frozen", False):
                    res = shell32.ShellExecuteW(
                        None, "runas", sys.executable, "--replace", str(APP_DIR), 1
                    )
                    if int(res or 0) > 32:
                        self.shutdown()
                else:
                    admin_script = APP_DIR / "Start-InsightsPopup-Admin.ps1"
                    if admin_script.exists():
                        subprocess.Popen(
                            [
                                "powershell.exe",
                                "-NoProfile",
                                "-ExecutionPolicy",
                                "Bypass",
                                "-WindowStyle",
                                "Hidden",
                                "-File",
                                str(admin_script),
                            ],
                            creationflags=0x08000000,  # CREATE_NO_WINDOW
                        )
        elif action == CMD_QUIT:
            self.shutdown()

    def _tick(self) -> None:
        # Process events & hotkey/tray actions
        while True:
            try:
                ev = self.events.get_nowait()
            except queue.Empty:
                break
            self._handle_event(ev)

        while True:
            try:
                act = self.actions.get_nowait()
            except queue.Empty:
                break
            self._handle_action(act)

        now = time.time()
        # Pulse dot & refresh timer while visible
        if self.visible:
            if self.mode == "recording":
                self._pulse_on = int(now * 2) % 2 == 0
                self._render()
            if now - self._last_topmost_assert >= 0.5:
                self._last_topmost_assert = now
                self._assert_topmost()
            if self.hide_deadline and now >= self.hide_deadline:
                if self.mode == "saved":
                    self._sync_state_from_parser()
                self.hide_popup()

        self.root.after(200, self._tick)

    def run(self) -> None:
        self.watcher.start()
        self.hotkey.start()
        self.tray.start()

        self._sync_state_from_parser()
        if self.cfg.get("show_on_start_app", True):
            hk = self.cfg.get("hotkey", "Alt+X")
            if self.mode == "standby":
                self.subtitle = f"Popup ready  •  Press {hk}"
            self.show_popup(auto_hide_s=3.5)

        self.root.after(200, self._tick)
        self.root.mainloop()

    def shutdown(self) -> None:
        try:
            self.watcher.stop()
            self.hotkey.stop()
            self.tray.stop()
        finally:
            self.root.quit()
            self.root.destroy()


def _terminate_existing_instances() -> None:
    """Stop any other running InsightsPopup.exe or insights_popup.pyw instance."""
    my_pid = os.getpid()
    ps_cmd = (
        "Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | "
        "Where-Object { "
        f"$_.ProcessId -ne {my_pid} -and ("
        "$_.Name -eq 'InsightsPopup.exe' -or "
        "(($_.Name -eq 'pythonw.exe' -or $_.Name -eq 'python.exe') -and $_.CommandLine -like '*insights_popup.pyw*')"
        ") } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"
    )
    try:
        subprocess.run(
            ["powershell.exe", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps_cmd],
            timeout=6,
            creationflags=0x08000000,
        )
        time.sleep(0.5)
    except Exception:
        pass


def main() -> int:
    replace = "--replace" in sys.argv
    if replace:
        _terminate_existing_instances()

    # Single-instance mutex so launching twice won't stack duplicates
    mutex = kernel32.CreateMutexW(None, False, "Local\\InsightsCaptureExternalPopupMutex")
    if kernel32.GetLastError() == ERROR_ALREADY_EXISTS:
        return 0
    try:
        cfg = load_config()
        app = InsightsPopupApp(cfg)
        app.run()
        return 0
    finally:
        if mutex:
            kernel32.CloseHandle(mutex)


if __name__ == "__main__":
    raise SystemExit(main())
