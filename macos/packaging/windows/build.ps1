# Build the patched engine, run the app tests and package the Windows x64 zip.
# Run from the repository root after install-prerequisites.ps1. The PS5 helper
# must already be built on the host (make payload) and copied with the source,
# together with .cache\ffmpeg-<version>-decode-win64.zip from build-deps.py.
$ErrorActionPreference = 'Stop'
$env:ORBIT_PLAY_JOBS = '2'  # fits a 4 GB build VM; raise on larger machines
$env:PIP_DEFAULT_TIMEOUT = '120'
# PySDL3 judges SDL3 by the processor (ARM64 here), not this x64 Python.
$env:SDL_DISABLE_METADATA = '1'
# Windows PowerShell does not stop on a failing native command; check each one.
function Invoke-Step {
  param([Parameter(Mandatory)][string]$Program, [Parameter(ValueFromRemainingArguments)][string[]]$Arguments)
  & $Program @Arguments
  if ($LASTEXITCODE) { throw "$Program $($Arguments -join ' ') failed with exit code $LASTEXITCODE" }
}
$root = Resolve-Path (Join-Path $PSScriptRoot '..\..\..')
Set-Location $root
$helper = Join-Path $root 'ps5\build\orbit-play.elf'
if (-not (Test-Path $helper)) { throw 'Build the PS5 helper first: make payload' }
# x64 MSVC environment; on Windows on ARM these x64 tools run under emulation.
$vswhere = "${env:ProgramFiles(x86)}\Microsoft Visual Studio\Installer\vswhere.exe"
$vs = & $vswhere -latest -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath
cmd /c "`"$vs\VC\Auxiliary\Build\vcvarsall.bat`" x64 && set" | ForEach-Object {
  if ($_ -match '^([^=]+)=(.*)$') { [Environment]::SetEnvironmentVariable($matches[1], $matches[2]) }
}
# Tools installed after this session started (winget links, LLVM) are not on its PATH yet.
$saved = [Environment]::GetEnvironmentVariable('Path', 'Machine') + ';' + [Environment]::GetEnvironmentVariable('Path', 'User')
$env:Path = "$env:ProgramFiles\LLVM\bin;$env:LOCALAPPDATA\Microsoft\WinGet\Links;$env:Path;$saved"
# vcvarsall points VCPKG_ROOT at Visual Studio's bundled vcpkg; use the pinned clone.
$env:VCPKG_ROOT = 'C:\vcpkg'
$venv = Join-Path $root '.cache\venv-windows-x64'
if (-not (Test-Path "$venv\Scripts\python.exe")) { Invoke-Step py -3.14-64 -m venv $venv }
$py = "$venv\Scripts\python.exe"
Invoke-Step $py -m pip install --quiet -r app\requirements.txt -r app\requirements-build.txt
Push-Location app; Invoke-Step $py tools\setup-controller.py; Pop-Location
Invoke-Step $py app\tools\setup-engine.py
# The app tests start the Orbit Link node this package bundles (make link-nodes).
$env:ORBIT_PLAY_LINK_NODE = Join-Path $root 'link\dist\node\windows-x64\orbit-link-node.exe'
if (-not (Test-Path $env:ORBIT_PLAY_LINK_NODE)) { throw 'Copy the Orbit Link node first: make link-nodes' }
Push-Location app
Invoke-Step $py -m unittest discover -s tests
Invoke-Step $py tools\package.py --helper $helper --installer
Pop-Location
# Record the exact Python packages this build used, next to the macOS lock.
& $py -m pip list --format=freeze --exclude pip --exclude setuptools | Set-Content -Encoding ascii app\locks\windows-x64-py314.txt
Write-Host 'Windows x64 build ready in dist\windows-x64. Copy that folder to dist/ on the release machine.'
