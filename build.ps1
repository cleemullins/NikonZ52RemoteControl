# Builds the camera process: .\build.ps1   ->  build\nikcam.exe (and nikcam.pdb for reading crash dumps)
# .\build.ps1 -Package also updates bin\nikcam.zip, the ready-made copy that setup.ps1 uses. Do that after every change
# to camera\nikcam.cpp: a test checks that the two belong together. The zip also holds the SDK's runtime files (NOTICE.md).
param([switch]$Package, [string]$Sdk = (Join-Path $PSScriptRoot 'NikonSDKv2\Module\Win'))
$ErrorActionPreference = 'Stop'
$vswhere = 'C:\Program Files (x86)\Microsoft Visual Studio\Installer\vswhere.exe'
if (-not (Test-Path $vswhere)) { throw 'Visual Studio is not installed' }
$vs = & $vswhere -all -products * -latest -property installationPath
$vars = Join-Path $vs 'VC\Auxiliary\Build\vcvars64.bat'
if (-not (Test-Path $vars)) { throw 'the "Desktop development with C++" workload is not installed' }
$headers = Join-Path $Sdk 'HeaderFile'
if (-not (Test-Path (Join-Path $headers 'Maid3.h'))) { throw "Nikon SDK headers not found in $headers" }
$out = Join-Path $PSScriptRoot 'build'
New-Item -ItemType Directory -Force $out | Out-Null
$src = Join-Path $PSScriptRoot 'camera\nikcam.cpp'
# No UNICODE: the SDK's own string type must stay 8-bit.
$cl = 'cl /nologo /std:c++17 /EHsc /MD /O2 /Zi /W3 /utf-8 /D_CRT_SECURE_NO_WARNINGS /I"{0}" "{1}" /Fe:nikcam.exe /Fd:nikcam-obj.pdb /link /DEBUG /PDB:nikcam.pdb /PDBALTPATH:nikcam.pdb /OPT:REF /OPT:ICF' -f $headers, $src
$bat = Join-Path $out 'build.cmd'
"@echo off`r`ncall `"$vars`" >nul`r`ncd /d `"$out`"`r`n$cl`r`n" | Set-Content -Encoding ascii $bat
& cmd /c $bat
if ($LASTEXITCODE) { throw "build failed ($LASTEXITCODE)" }
Get-Item (Join-Path $out 'nikcam.exe') | Select-Object FullName, Length, LastWriteTime | Format-List
if ($Package) {
  $text = [IO.File]::ReadAllText($src).Replace("`r`n", "`n")
  $sum = [BitConverter]::ToString([Security.Cryptography.SHA256]::Create().ComputeHash([Text.Encoding]::UTF8.GetBytes($text))).Replace('-', '').ToLower()
  [IO.File]::WriteAllText((Join-Path $out 'nikcam.source.sha256'), $sum)
  $nikon = Join-Path $out 'nikon'
  New-Item -ItemType Directory -Force (Join-Path $PSScriptRoot 'bin'), $nikon | Out-Null
  # Only what the app needs to run. Never the SDK's documents, headers or samples.
  foreach ($f in 'ControlServiceLayer.dll', 'NkdPTP.dll', 'NkRoyalmile.dll', 'dnssd.dll', 'DC_PTP_Config.config', 'MaidLayer.config', 'RangeValue.config') {
    Copy-Item (Join-Path $Sdk "BinaryFile\$f") $nikon -Force
  }
  Compress-Archive -Force -DestinationPath (Join-Path $PSScriptRoot 'bin\nikcam.zip') -Path (Join-Path $out 'nikcam.exe'), (Join-Path $out 'nikcam.source.sha256'), $nikon, (Join-Path $PSScriptRoot 'NOTICE.md')
  'updated bin\nikcam.zip'
}
