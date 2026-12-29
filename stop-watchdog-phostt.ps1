<#
.SYNOPSIS
    Stops the STT watchdog and the server it runs. Use stop-watchdog-phostt.bat.

.DESCRIPTION
    Stops the watchdog first, otherwise it would restart the server. Only touches
    processes started from this folder, not other watchdogs on the machine.
#>
$ErrorActionPreference = 'Stop'

$watchdog = Join-Path $PSScriptRoot 'watchdog-phostt.ps1'
$mainPy = Join-Path $PSScriptRoot 'src\main.py'
$pidPath = Join-Path $PSScriptRoot 'watchdog.pid'

function Test-Mentions {
    param($Process, [string]$Text)
    return $Process.CommandLine -and $Process.CommandLine.IndexOf($Text, [StringComparison]::OrdinalIgnoreCase) -ge 0
}

$savedPid = 0
$savedAt = [DateTime]::MinValue
if (Test-Path $pidPath) {
    $null = [int]::TryParse("$(Get-Content $pidPath -Raw)".Trim(), [ref]$savedPid)
    $savedAt = (Get-Item $pidPath).LastWriteTime
}

$failed = $false
$stopped = 0
function Stop-Found {
    param($Processes, [string]$Label)
    foreach ($p in $Processes) {
        try {
            Stop-Process -Id $p.ProcessId -Force
            Write-Host ("Stopped {0} (PID {1})." -f $Label, $p.ProcessId)
            $script:stopped++
        } catch {
            # Already gone is fine: the server's processes end together.
            if (Get-Process -Id $p.ProcessId -ErrorAction SilentlyContinue) {
                Write-Host ("Could not stop {0} (PID {1}): {2}" -f $Label, $p.ProcessId, $_.Exception.Message)
                $script:failed = $true
            }
        }
    }
}

# The PID file finds a watchdog started by hand with a relative path. The start
# time check guards against Windows having reused the PID.
Stop-Found @(Get-CimInstance Win32_Process -Filter "Name='powershell.exe'" | Where-Object {
    $_.ProcessId -ne $PID -and ((Test-Mentions $_ $watchdog) -or
        ($_.ProcessId -eq $savedPid -and $_.CreationDate -le $savedAt))
}) 'watchdog'

Stop-Found @(Get-CimInstance Win32_Process -Filter "Name='python.exe' OR Name='cmd.exe'" |
    Where-Object { Test-Mentions $_ "`"$mainPy`"" }) 'server'

if ($failed) {
    Write-Host 'Try again from an administrator Command Prompt.'
    exit 1
}
if ($stopped -eq 0) {
    Write-Host 'Nothing was running from this folder (or it runs under another Windows account: try as administrator).'
} else {
    # Shown by the status window that start-watchdog-phostt.bat leaves open.
    $line = '{0} [INFO] stopped by stop-watchdog-phostt.bat' -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss')
    try { Add-Content -Path (Join-Path $PSScriptRoot 'watchdog.log') -Value $line -Encoding utf8 } catch {}
}
Remove-Item $pidPath -ErrorAction SilentlyContinue
exit 0
