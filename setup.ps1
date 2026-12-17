<#
.SYNOPSIS
Sets up nikcontrol: Python packages, the camera program and the Nikon SDK's configuration.

.DESCRIPTION
    powershell -ExecutionPolicy Bypass -File setup.ps1            use the ready-made camera program in bin\nikcam.zip
    powershell -ExecutionPolicy Bypass -File setup.ps1 -Build     build it here instead (needs Visual Studio with C++, and the Nikon SDK in NikonSDKv2)

Safe to run again. Nothing outside this folder changes, except the SDK's three configuration files in
%LOCALAPPDATA%\Nikon\NXTether. Existing ones are backed up.
#>
param([switch]$Build)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
Set-Location $PSScriptRoot

function Step($text) { Write-Host "`n== $text" -ForegroundColor Cyan }
function Stop-Setup($text) { Write-Host "`nSETUP STOPPED: $text" -ForegroundColor Red; exit 1 }

Step 'Python packages'
$python = Get-Command python -ErrorAction SilentlyContinue
if (-not $python) { Stop-Setup 'Python is not installed, or not on the PATH. Install 3.12 or later from https://www.python.org' }
& python -c "import sys; sys.exit(sys.version_info < (3, 12))"
if ($LASTEXITCODE) { Stop-Setup 'Python 3.12 or later is needed.' }
if (-not (Test-Path '.venv\Scripts\python.exe')) { & python -m venv .venv; if ($LASTEXITCODE) { Stop-Setup 'could not create the Python environment in .venv' } }
$py = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
& $py -m pip install --quiet --disable-pip-version-check -r requirements.txt
if ($LASTEXITCODE) { Stop-Setup 'installing the Python packages failed: see above' }
'installed in .venv'

Step 'Camera program'
New-Item -ItemType Directory -Force build | Out-Null
try { Expand-Archive 'bin\nikcam.zip' build -Force }
catch { Stop-Setup "could not unpack bin\nikcam.zip into build: $($_.Exception.Message) If the app is running, close it first" }
"unpacked from bin\nikcam.zip, with Nikon's runtime files"
if ($Build) {
  & powershell -NoProfile -ExecutionPolicy Bypass -File build.ps1
  if ($LASTEXITCODE) { Stop-Setup 'the build failed: see above' }
}
if (-not (Test-Path "$env:SystemRoot\System32\vcruntime140_1.dll")) {
  Stop-Setup 'the Microsoft Visual C++ Redistributable (x64) is missing: https://aka.ms/vs/17/release/vc_redist.x64.exe'
}

Step 'SDK configuration'
& powershell -NoProfile -ExecutionPolicy Bypass -File tools\install-sdk-config.ps1
if ($LASTEXITCODE) { Stop-Setup 'installing the SDK configuration failed: see above' }

Write-Host "`nREADY" -ForegroundColor Green
@'
Camera:  set it to AF-S with the lens switch on A or M/A, connect it by USB, and close other camera programs.
Window:  .\start.cmd
Agents:  .\start.cmd -headless     runs only the MCP server, at http://127.0.0.1:50510/mcp
'@
