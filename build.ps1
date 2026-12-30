#Requires -Version 5.1
<#
.SYNOPSIS
    一键打包单文件 exe：dist\ValorantCNLive.exe

.DESCRIPTION
    1) 若 shell\VacShell.exe 不存在，先调用 host\build_host.ps1 编译无边框窗口宿主；
    2) 创建 .venv-build 虚拟环境并安装 requirements-dev.txt（或用 -Python 指定已装好依赖的解释器）；
    3) 调用 PyInstaller 按 ValorantCNLive.spec 打包。

.EXAMPLE
    .\build.ps1
    .\build.ps1 -Python C:\Python313\python.exe
    .\build.ps1 -SkipHost
#>
param(
    [string]$Python = "",
    [switch]$SkipHost
)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $root

if (-not $SkipHost -and -not (Test-Path (Join-Path $root "shell\VacShell.exe"))) {
    Write-Host "[build] shell\VacShell.exe 不存在，先编译窗口宿主 ..."
    & (Join-Path $root "host\build_host.ps1")
    if ($LASTEXITCODE -ne 0) { throw "编译窗口宿主失败" }
}

$py = $Python
if (-not $py) {
    $venvDir = Join-Path $root ".venv-build"
    $venvPy = Join-Path $venvDir "Scripts\python.exe"
    if (-not (Test-Path $venvPy)) {
        Write-Host "[build] 创建打包用虚拟环境 .venv-build ..."
        $pyLauncher = Get-Command py -ErrorAction SilentlyContinue
        if ($pyLauncher) {
            & py -3 -m venv $venvDir
        } else {
            & python -m venv $venvDir
        }
        if ($LASTEXITCODE -ne 0 -or -not (Test-Path $venvPy)) {
            throw "创建虚拟环境失败：请先安装 Python 3.12/3.13 并勾选 Add python.exe to PATH"
        }
    }
    $py = $venvPy
    Write-Host "[build] 安装依赖（mitmproxy + pyinstaller）..."
    & $py -m pip install --disable-pip-version-check -q -r requirements-dev.txt
    if ($LASTEXITCODE -ne 0) { throw "pip 安装依赖失败，请检查网络" }
}

Write-Host "[build] PyInstaller 打包中 ..."
& $py -m PyInstaller --noconfirm ValorantCNLive.spec
if ($LASTEXITCODE -ne 0) { throw "PyInstaller 打包失败" }

$exe = Join-Path $root "dist\ValorantCNLive.exe"
if (-not (Test-Path $exe)) { throw "未找到打包产物 dist\ValorantCNLive.exe" }
$f = Get-Item $exe
$sha = (Get-FileHash $exe -Algorithm SHA256).Hash
Write-Host ""
Write-Host "[build] 完成：$exe"
Write-Host ("        大小：{0:N0} 字节" -f $f.Length)
Write-Host "        SHA-256：$sha"
