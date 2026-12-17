# Installs the Nikon SDK's three config files where the SDK reads them, after backing up
# the copies already there. Run with -Restore to put a backup back.
#   .\tools\install-sdk-config.ps1
#   .\tools\install-sdk-config.ps1 -Restore .local\sdk-config-backup\<folder>
param([string]$Restore)
$ErrorActionPreference = 'Stop'
$root   = Split-Path $PSScriptRoot
$target = Join-Path $env:LOCALAPPDATA 'Nikon\NXTether'
$files  = 'DC_PTP_Config.config', 'MaidLayer.config', 'RangeValue.config'
$source = if ($Restore) { (Resolve-Path $Restore).Path } else { Join-Path $root 'NikonSDKv2\Module\Win\BinaryFile' }

foreach ($f in $files) { if (-not (Test-Path (Join-Path $source $f))) { throw "missing $f in $source" } }
if (Get-Process ControlMyNikon, NXTether -ErrorAction SilentlyContinue) { throw 'close ControlMyNikon and NX Tether first' }
New-Item -ItemType Directory -Force $target | Out-Null

$same = $true
foreach ($f in $files) {
  $t = Join-Path $target $f
  if (-not (Test-Path $t) -or (Get-FileHash $t).Hash -ne (Get-FileHash (Join-Path $source $f)).Hash) { $same = $false }
}
if ($same) { 'already installed, nothing to do'; return }

$backup = Join-Path $root ('.local\sdk-config-backup\' + (Get-Date -Format 'yyyy-MM-ddTHH-mm-ss'))
New-Item -ItemType Directory -Force $backup | Out-Null
foreach ($f in $files) {
  $t = Join-Path $target $f
  if (Test-Path $t) {
    Copy-Item $t $backup
    if ((Get-FileHash $t).Hash -ne (Get-FileHash (Join-Path $backup $f)).Hash) { throw "backup of $f does not match" }
  }
}
"backed up to $backup"
foreach ($f in $files) {
  Copy-Item (Join-Path $source $f) $target -Force
  if ((Get-FileHash (Join-Path $target $f)).Hash -ne (Get-FileHash (Join-Path $source $f)).Hash) { throw "$f did not copy correctly" }
  "installed $f"
}
'done'
