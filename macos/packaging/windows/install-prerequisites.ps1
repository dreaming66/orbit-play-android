# One-time setup of an x64 Orbit Play build environment on Windows (x64, or
# Windows on ARM where the x64 tools run under emulation). Run in an admin
# PowerShell. Installs Visual Studio Build Tools (C++ x64), LLVM, CMake, Ninja,
# Git, x64 Python 3.14, Inno Setup (for the setup program) and vcpkg at C:\vcpkg
# (pinned to upstream's tag).
$ErrorActionPreference = 'Stop'
$common = @('--accept-source-agreements', '--accept-package-agreements', '--silent', '--disable-interactivity')
winget install --id Microsoft.VisualStudio.2022.BuildTools @common --override `
  '--quiet --wait --norestart --add Microsoft.VisualStudio.Workload.VCTools --add Microsoft.VisualStudio.Component.VC.Tools.x86.x64 --add Microsoft.VisualStudio.Component.Windows11SDK.22621 --includeRecommended'
winget install --id LLVM.LLVM --architecture x64 @common
winget install --id Kitware.CMake @common
winget install --id Ninja-build.Ninja @common
winget install --id Git.Git @common
winget install --id Python.Python.3.14 --architecture x64 @common
winget install --id JRSoftware.InnoSetup @common
$env:Path = [Environment]::GetEnvironmentVariable('Path', 'Machine') + ';' + [Environment]::GetEnvironmentVariable('Path', 'User')
if (-not (Test-Path C:\vcpkg)) {
  git clone --branch 2026.07.29 --depth 1 https://github.com/microsoft/vcpkg C:\vcpkg
  & C:\vcpkg\bootstrap-vcpkg.bat -disableMetrics
}
[Environment]::SetEnvironmentVariable('VCPKG_ROOT', 'C:\vcpkg', 'Machine')
Write-Host 'Orbit Play Windows build prerequisites installed.'
