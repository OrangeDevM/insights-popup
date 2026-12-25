# Stop Insights Capture External Popup (standalone EXE or Python script)
Set-StrictMode -Version Latest
$ErrorActionPreference = "Continue"

try {
    $found = $false
    $exes = Get-Process -Name "InsightsPopup" -ErrorAction SilentlyContinue
    if ($exes) {
        foreach ($p in $exes) {
            Stop-Process -Id $p.Id -Force -ErrorAction SilentlyContinue
            Write-Output ("[OK] Stopped InsightsPopup.exe PID " + $p.Id)
            $found = $true
        }
    }

    $pys = Get-CimInstance Win32_Process -Filter "Name = 'pythonw.exe' OR Name = 'python.exe'" -ErrorAction SilentlyContinue |
        Where-Object { $_.CommandLine -and ($_.CommandLine -like "*insights_popup.pyw*") }
    if ($pys) {
        foreach ($p in $pys) {
            Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue
            Write-Output ("[OK] Stopped insights_popup.pyw PID " + $p.ProcessId)
            $found = $true
        }
    }

    if (-not $found) {
        Write-Output "[i] Insights Popup is not currently running."
    }
    exit 0
}
catch {
    Write-Warning "[!] Error stopping Insights Popup: $_"
    exit 1
}
