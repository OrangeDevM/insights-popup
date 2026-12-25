# Start Insights Capture External Popup (windowless via pythonw)
Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$AppScript = Join-Path $ScriptDir "insights_popup.pyw"

try {
    $pythonw = Get-Command "pythonw.exe" -ErrorAction SilentlyContinue
    if (-not $pythonw) {
        $python = Get-Command "python.exe" -ErrorAction SilentlyContinue
        if (-not $python) {
            throw "pythonw.exe / python.exe not found in PATH."
        }
        $pyDir = Split-Path -Parent $python.Source
        $candidate = Join-Path $pyDir "pythonw.exe"
        if (Test-Path $candidate) {
            $exe = $candidate
        }
        else {
            $exe = $python.Source
        }
    }
    else {
        $exe = $pythonw.Source
    }

    Start-Process -FilePath $exe -ArgumentList ('"' + $AppScript + '"') -WorkingDirectory $ScriptDir
    Write-Output "[OK] Insights Popup started. Press Alt+X to toggle, or use the system tray icon."
    exit 0
}
catch {
    Write-Warning "[!] Failed to start Insights Popup: $_"
    exit 1
}
