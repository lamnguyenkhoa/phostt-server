<#
.SYNOPSIS
    Keeps the phostt STT server running on Windows.

.DESCRIPTION
    Starts the server hidden, then watches both the process (crash, or someone
    closing it) and GET /health (hang). Restarts it with increasing delays.

    State changes go to watchdog.log, the server's own output to server.log.
    Normally launched by start-watchdog-phostt.bat and stopped by stop-watchdog-phostt.bat.

    Don't rename this to watchdog.ps1: atoma-nl-api's stop script kills every
    process on the machine whose command line contains that name.
#>
[CmdletBinding()]
param(
    [int]$IntervalSeconds = 10,
    # Consecutive failed health checks before a restart.
    [int]$FailureThreshold = 3,
    [int]$HealthTimeoutSeconds = 10,
    # How long a fresh start may take to answer its first health check. Generous,
    # in case the server has to download models (start-watchdog-phostt.bat normally
    # does that beforehand).
    [int]$StartupTimeoutSeconds = 600
)

$ErrorActionPreference = 'Stop'

$appDir = $PSScriptRoot
$mainPy = Join-Path $appDir 'src\main.py'
$logPath = Join-Path $appDir 'watchdog.log'
$serverLog = Join-Path $appDir 'server.log'
$pidPath = Join-Path $appDir 'watchdog.pid'
$maxLogBytes = 10MB
Set-Location $appDir

function Write-Log {
    param([string]$Level, [string]$Message)
    $line = '{0} [{1}] {2}' -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $Level, $Message
    Write-Host $line
    # A log file that is briefly locked must not take the watchdog down.
    try { Add-Content -Path $logPath -Value $line -Encoding utf8 } catch {}
}

function Limit-Log {
    param([string]$Path)
    try {
        if ((Test-Path $Path) -and (Get-Item $Path).Length -gt $maxLogBytes) {
            Move-Item $Path "$Path.1" -Force
        }
    } catch { Write-Log WARN ("could not rotate {0}: {1}" -f $Path, $_.Exception.Message) }
}

# Reads .env with the same parser the run scripts use. Variables that are already
# set in the environment win.
function Import-DotEnv {
    if (-not (Test-Path (Join-Path $appDir '.env'))) { return }
    $json = & $python -m dotenv -f .env list --format json
    if ($LASTEXITCODE -ne 0) { throw 'could not read .env' }
    foreach ($p in (($json -join "`n") | ConvertFrom-Json).PSObject.Properties) {
        if ($null -ne $p.Value -and -not (Test-Path "Env:$($p.Name)")) {
            [Environment]::SetEnvironmentVariable($p.Name, $p.Value)
        }
    }
}

function Test-Health {
    try {
        $r = Invoke-WebRequest -Uri $healthUrl -TimeoutSec $HealthTimeoutSeconds -UseBasicParsing
        return $r.StatusCode -eq 200
    } catch { return $false }
}

# Servers started from this folder by a watchdog: only those have the full path
# of this folder's main.py on their command line.
function Stop-App {
    $found = @(Get-CimInstance Win32_Process -Filter "Name='python.exe' OR Name='cmd.exe'" |
        Where-Object { $_.CommandLine -and $_.CommandLine.IndexOf("`"$mainPy`"", [StringComparison]::OrdinalIgnoreCase) -ge 0 })
    foreach ($p in $found) {
        Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue
    }
    if ($found.Count -gt 0) { Start-Sleep -Seconds 1 }
}

function Start-App {
    Limit-Log $serverLog
    Limit-Log $logPath
    # cmd does the redirection because Start-Process can only overwrite a log.
    $command = '/d /c ""{0}" "{1}" >> "{2}" 2>&1"' -f $python, $mainPy, $serverLog
    $p = Start-Process -FilePath $env:ComSpec -ArgumentList $command -WorkingDirectory $appDir -WindowStyle Hidden -PassThru
    $null = $p.Handle   # without this, ExitCode is empty later
    Write-Log INFO ("started the server (PID {0})" -f $p.Id)
    return $p
}

# One watchdog per folder; a second copy exits.
$mutexName = 'Global\phostt-stt-watchdog-' + ($appDir.ToLowerInvariant() -replace '[^a-z0-9]', '_')
try {
    $mutex = New-Object System.Threading.Mutex($false, $mutexName)
    try { $acquired = $mutex.WaitOne(0) }
    catch [System.Threading.AbandonedMutexException] { $acquired = $true }   # previous one was killed
} catch { $acquired = $false }   # held by another Windows account
if (-not $acquired) {
    Write-Log INFO 'another watchdog is already running for this folder; exiting'
    exit 0
}

try {
    Set-Content -Path $pidPath -Value $PID -Encoding ascii

    # Offline bundle first, then the environment uv creates.
    $python = @('python\python.exe', '.venv\Scripts\python.exe') |
        ForEach-Object { Join-Path $appDir $_ } | Where-Object { Test-Path $_ } | Select-Object -First 1
    if (-not $python) { throw 'no Python found; use start-watchdog-phostt.bat, which installs it' }

    Import-DotEnv
    if (-not $env:PYTHONIOENCODING) { $env:PYTHONIOENCODING = 'utf-8' }
    $env:PYTHONUNBUFFERED = '1'

    $port = if ($env:PORT) { [int]$env:PORT } else { 8123 }
    $hostName = $env:HOST
    if (-not $hostName -or $hostName -in @('0.0.0.0', '::')) { $hostName = '127.0.0.1' }
    $scheme = if ($env:SSL_CERTFILE) { 'https' } else { 'http' }
    $healthUrl = '{0}://{1}:{2}/health' -f $scheme, $hostName, $port

    [Net.WebRequest]::DefaultWebProxy = $null
    if ($scheme -eq 'https') {
        # The certificate is normally self-signed. This affects only this process,
        # which connects to nothing but its own server.
        [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
        Add-Type 'public class TrustAll : System.Net.ICertificatePolicy { public bool CheckValidationResult(System.Net.ServicePoint s, System.Security.Cryptography.X509Certificates.X509Certificate c, System.Net.WebRequest r, int p) { return true; } }'
        [Net.ServicePointManager]::CertificatePolicy = New-Object TrustAll
    }

    Write-Log INFO ("watchdog starting (PID {0}); health={1}" -f $PID, $healthUrl)
    Stop-App   # left over if a previous watchdog was killed

    $proc = $null
    $backoff = 0
    $failures = 0
    $healthy = $false
    $portWarned = $false

    while ($true) {
        if ($null -eq $proc -or $proc.HasExited) {
            if ($null -ne $proc) {
                Write-Log ERROR ("the server exited (exit code {0}); see server.log" -f $proc.ExitCode)
                $proc = $null
                Stop-App
            }
            if ($backoff -gt 0) {
                Write-Log INFO ("restarting in {0}s" -f $backoff)
                Start-Sleep -Seconds $backoff
            }
            # Something else (such as run-phostt-server.bat) has the port: wait for it.
            if (Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue) {
                if (-not $portWarned) { Write-Log WARN ("port {0} is used by another program; waiting for it to be free" -f $port) }
                $portWarned = $true
                $backoff = 0
                Start-Sleep -Seconds $IntervalSeconds
                continue
            }
            $portWarned = $false
            $proc = Start-App
            $startedAt = Get-Date
            $failures = 0
            $healthy = $false
            # 5 -> 10 -> 20 -> 40 -> 60s; back to 0 once healthy.
            $backoff = if ($backoff -eq 0) { 5 } else { [Math]::Min($backoff * 2, 60) }
        }

        # Returns early if the server exits, so a crash is noticed at once.
        if ($proc.WaitForExit($IntervalSeconds * 1000)) { continue }

        if (Test-Health) {
            if (-not $healthy) { Write-Log INFO 'the server is healthy' }
            elseif ($failures -gt 0) { Write-Log INFO ("health recovered after {0} failure(s)" -f $failures) }
            $healthy = $true
            $failures = 0
            $backoff = 0
            continue
        }

        if (-not $healthy -and ((Get-Date) - $startedAt).TotalSeconds -lt $StartupTimeoutSeconds) { continue }

        $failures++
        Write-Log WARN ("health check failed ({0}/{1})" -f $failures, $FailureThreshold)
        if ($failures -ge $FailureThreshold) {
            Write-Log ERROR 'the server is not responding; restarting it'
            Stop-App
            $proc = $null
        }
    }
} catch {
    Write-Log ERROR ("watchdog failed: {0}" -f $_.Exception.Message)
    exit 1
} finally {
    # Runs on Ctrl+C too, so the server never outlives the watchdog.
    Write-Log INFO 'watchdog shutting down'
    Stop-App
    Remove-Item $pidPath -ErrorAction SilentlyContinue
    $mutex.ReleaseMutex()
    $mutex.Dispose()
}
