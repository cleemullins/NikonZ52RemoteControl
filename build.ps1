# Builds the camera process: .\build.ps1   ->  build\nikcam.exe (and nikcam.pdb for reading crash dumps)
param([string]$Sdk = (Join-Path $PSScriptRoot 'NikonSDKv2\Module\Win'))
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
