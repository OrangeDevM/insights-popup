# Start Insights Capture External Popup as Administrator
# Elevates first (so canceling UAC keeps any existing instance running),
# stops any existing popup instance to release the single-instance mutex,
# then starts pythonw.exe elevated with no console window.
param(
    [switch]$Elevated
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$ScriptPath = $MyInvocation.MyCommand.Path
$AppScript = Join-Path $ScriptDir "insights_popup.pyw"

function Test-IsAdmin {
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = New-Object Security.Principal.WindowsPrincipal($identity)
    return $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

try {
    if ((-not $Elevated) -and (-not (Test-IsAdmin))) {
        $argList = @(
            "-NoProfile",
            "-ExecutionPolicy", "Bypass",
            "-WindowStyle", "Hidden",
            "-File", ('"' + $ScriptPath + '"'),
            "-Elevated"
        )
        Start-Process -FilePath "powershell.exe" -ArgumentList $argList -Verb RunAs -WindowStyle Hidden
        exit 0
    }

    # Stop any existing instance so the elevated one acquires the mutex cleanly
    $existing = Get-CimInstance Win32_Process -Filter "Name = 'pythonw.exe' OR Name = 'python.exe'" -ErrorAction SilentlyContinue |
        Where-Object { $_.CommandLine -and ($_.CommandLine -like "*insights_popup.pyw*") }
    if ($existing) {
        foreach ($proc in $existing) {
            Stop-Process -Id $proc.ProcessId -Force -ErrorAction SilentlyContinue
        }
        Start-Sleep -Milliseconds 500
    }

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
    Write-Output "[OK] Insights Popup started as Administrator."
    exit 0
}
catch {
    Write-Warning "[!] Failed to start Insights Popup as Admin: $_"
    exit 1
}
