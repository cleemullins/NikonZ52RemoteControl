<#
.SYNOPSIS
Sets up nikcontrol: Python packages, the camera program, the Nikon SDK's configuration and the MCP access token.

.DESCRIPTION
    powershell -ExecutionPolicy Bypass -File setup.ps1            use the ready-made camera program in bin\nikcam.zip
    powershell -ExecutionPolicy Bypass -File setup.ps1 -Build     build it here instead (needs Visual Studio with C++)

Safe to run again. Nothing outside this folder changes, except: the SDK's three configuration files in
%LOCALAPPDATA%\Nikon\NXTether (existing ones are backed up), and the user environment variable NIKCONTROL_TOKEN.
#>
param([switch]$Build)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
Set-Location $PSScriptRoot

function Step($text) { Write-Host "`n== $text" -ForegroundColor Cyan }
function Stop-Setup($text) { Write-Host "`nSETUP STOPPED: $text" -ForegroundColor Red; exit 1 }

Step 'Nikon SDK'
if (-not (Test-Path 'NikonSDKv2\Module\Win\BinaryFile\ControlServiceLayer.dll')) {
  Stop-Setup @'
the Nikon Remote SDK v2 is not here. A person has to download it, because Nikon asks you to accept its licence:
  1. Open https://sdk.nikonimaging.com/apply/ (in Japanese: let the browser translate it).
  2. Choose the remote control category, then the Remote SDK v2 for the Z series, and accept the licence.
  3. Unpack it into this folder, so that this file exists:
     NikonSDKv2\Module\Win\BinaryFile\ControlServiceLayer.dll
  4. Run this script again.
'@
}
'found'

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
if ($Build) {
  & powershell -NoProfile -ExecutionPolicy Bypass -File build.ps1
  if ($LASTEXITCODE) { Stop-Setup 'the build failed: see above' }
} else {
  New-Item -ItemType Directory -Force build | Out-Null
  try { Expand-Archive 'bin\nikcam.zip' build -Force }
  catch { Stop-Setup "could not unpack bin\nikcam.zip into build: $($_.Exception.Message) If the app is running, close it first" }
  'unpacked from bin\nikcam.zip'
}
if (-not (Test-Path "$env:SystemRoot\System32\vcruntime140_1.dll")) {
  Stop-Setup 'the Microsoft Visual C++ Redistributable (x64) is missing: https://aka.ms/vs/17/release/vc_redist.x64.exe'
}

Step 'SDK configuration'
& powershell -NoProfile -ExecutionPolicy Bypass -File tools\install-sdk-config.ps1
if ($LASTEXITCODE) { Stop-Setup 'installing the SDK configuration failed: see above' }

Step 'MCP access token'
$token = & $py -c "from nikcontrol.server import token; print(token())"
if ($LASTEXITCODE -or -not $token) { Stop-Setup 'could not create the access token' }
if ([Environment]::GetEnvironmentVariable('NIKCONTROL_TOKEN', 'User') -eq $token) { 'already set' }
else {
  [Environment]::SetEnvironmentVariable('NIKCONTROL_TOKEN', $token, 'User')
  'set in NIKCONTROL_TOKEN. Restart your MCP client (such as Claude Code) so that it sees it'
}

Write-Host "`nREADY" -ForegroundColor Green
@'
Camera:  set it to AF-S with the lens switch on A or M/A, connect it by USB, and close other camera programs.
Window:  start.cmd
Agents:  start.cmd -headless       runs only the MCP server, at http://127.0.0.1:50510/mcp
'@
