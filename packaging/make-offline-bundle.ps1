# Builds a self-contained copy of the server for a Windows x64 machine without internet.
#
# Run on a Windows x64 machine WITH internet, from the project folder:
#   powershell -ExecutionPolicy ByPass -File packaging\make-offline-bundle.ps1
#
# Output: dist\phostt-server-offline\ and dist\phostt-server-offline.zip. The bundle holds
# a portable Python 3.12 with every package from uv.lock installed into it, plus src\,
# static\ and models\. The target machine needs neither uv nor Python nor internet.

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

$dist = Join-Path $root "dist"
$out = Join-Path $dist "phostt-server-offline"
$zip = Join-Path $dist "phostt-server-offline.zip"

function Invoke-Checked {
    param([string]$exe, [string[]]$argv)
    & $exe @argv
    if ($LASTEXITCODE -ne 0) { throw "$exe $($argv -join ' ') failed (exit code $LASTEXITCODE)" }
}

function Copy-Tree {
    param([string]$from, [string]$to)
    # robocopy exit codes below 8 mean success.
    robocopy $from $to /E /NFL /NDL /NJH /NJS /NP /XD __pycache__ | Out-Null
    if ($LASTEXITCODE -ge 8) { throw "robocopy $from -> $to failed (exit code $LASTEXITCODE)" }
}

if (-not (Get-Command uv -ErrorAction SilentlyContinue)) { throw "uv is not on PATH" }

# 1. Make sure .venv matches uv.lock, and the model is downloaded.
Invoke-Checked uv @("sync", "--frozen")
if (-not (Test-Path "models\encoder.int8.onnx") -or -not (Test-Path "models\silero_vad.onnx") -or -not (Test-Path "models\punctuation\MODEL_LICENSE.md")) {
    Invoke-Checked uv @("run", "--frozen", "src/download_model.py", "models")
}

# 2. Locate the uv-managed Python that .venv was built from.
$pyHome = (& ".venv\Scripts\python.exe" -c "import sys; print(sys.base_prefix)").Trim()
if (-not (Test-Path (Join-Path $pyHome "python.exe"))) { throw "No python.exe in $pyHome" }
Write-Host "Python: $pyHome"

# 3. Start clean.
if (Test-Path $out) { Remove-Item -Recurse -Force $out }
if (Test-Path $zip) { Remove-Item -Force $zip }
New-Item -ItemType Directory -Force $out | Out-Null

# 4. Copy the portable Python and install the locked packages into it.
$py = Join-Path $out "python\python.exe"
Copy-Tree $pyHome (Join-Path $out "python")
# uv marks its Pythons externally managed; this copy is private to the bundle.
Remove-Item -Force -ErrorAction SilentlyContinue (Join-Path $out "python\Lib\EXTERNALLY-MANAGED")

$req = Join-Path $dist "requirements-offline.txt"
Invoke-Checked uv @("export", "--frozen", "--no-dev", "--no-emit-project", "--no-header", "-o", $req)
Invoke-Checked uv @("pip", "install", "--python", $py, "--link-mode", "copy", "--compile-bytecode", "-r", $req)
Remove-Item -Force $req

# 5. Copy the app. .env and *.pem stay behind: they belong to this machine.
foreach ($d in @("src", "static", "models")) { Copy-Tree (Join-Path $root $d) (Join-Path $out $d) }
foreach ($f in @("hotwords.txt", ".env.example", "README.md", "INSTALL.md",
    "start-watchdog-phostt.bat", "stop-watchdog-phostt.bat", "watchdog-phostt.ps1", "stop-watchdog-phostt.ps1")) { Copy-Item $f $out }
Remove-Item -Force -ErrorAction SilentlyContinue (Join-Path $out "models\hotwords.active.txt")
Copy-Item (Join-Path $PSScriptRoot "offline-run-phostt-server.bat") (Join-Path $out "run-phostt-server.bat")

# 6. Smoke test: every package imports from the bundle's Python alone (-I ignores the
#    environment and user site-packages).
Invoke-Checked $py @("-I", "-c", "import sherpa_onnx, onnxruntime, fastapi, uvicorn, multipart, numpy, imageio_ffmpeg, cryptography, dotenv, websockets, httptools; print('imports OK')")
Invoke-Checked $py @("-I", "-c", "import imageio_ffmpeg, os; p = imageio_ffmpeg.get_ffmpeg_exe(); assert os.path.isfile(p), p; print('ffmpeg OK')")

# 7. Zip it (bsdtar ships with Windows 10+ and handles large files better than Compress-Archive).
Push-Location $dist
try { Invoke-Checked tar @("-a", "-c", "-f", "phostt-server-offline.zip", "phostt-server-offline") } finally { Pop-Location }

$size = "{0:N0} MB" -f ((Get-Item $zip).Length / 1MB)
Write-Host ""
Write-Host "Done: $zip ($size)"
Write-Host "On the target: unzip, then double-click run-phostt-server.bat."
