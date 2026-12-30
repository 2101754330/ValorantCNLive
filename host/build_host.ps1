#Requires -Version 5.1
<#
.SYNOPSIS
    编译无边框圆角窗口宿主 host\VacShell.cs -> shell\VacShell.exe

.DESCRIPTION
    需要 .NET Framework 4.x 自带的 csc.exe（Win10/11 默认已有）与 WebView2 SDK 的三个文件：
      shell\Microsoft.Web.WebView2.Core.dll
      shell\Microsoft.Web.WebView2.WinForms.dll
      shell\WebView2Loader.dll
    若 shell 目录里还没有这些 DLL，脚本会自动从 NuGet 下载
    Microsoft.Web.WebView2 1.0.2592.51 并提取（也可用 -SdkDir 指定本地已解压的 SDK 目录）。

.EXAMPLE
    .\host\build_host.ps1
    .\host\build_host.ps1 -SdkDir D:\sdk\webview2
#>
param(
    [string]$SdkDir = ""
)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$out = Join-Path $root "shell"
$cs = Join-Path $PSScriptRoot "VacShell.cs"
$ico = Join-Path $PSScriptRoot "app.ico"
$sdkVersion = "1.0.2592.51"

New-Item -ItemType Directory -Force -Path $out | Out-Null
foreach ($f in @($cs, $ico)) {
    if (-not (Test-Path $f)) { throw "缺少文件：$f" }
}

$core = Join-Path $out "Microsoft.Web.WebView2.Core.dll"
$winforms = Join-Path $out "Microsoft.Web.WebView2.WinForms.dll"
$loader = Join-Path $out "WebView2Loader.dll"

if (-not ((Test-Path $core) -and (Test-Path $winforms) -and (Test-Path $loader))) {
    $sdk = $SdkDir
    if (-not $sdk -or -not (Test-Path (Join-Path $sdk "lib\net462\Microsoft.Web.WebView2.Core.dll"))) {
        $ext = Join-Path $env:TEMP ("webview2-sdk-" + $sdkVersion)
        if (-not (Test-Path (Join-Path $ext "lib\net462\Microsoft.Web.WebView2.Core.dll"))) {
            $zip = Join-Path $env:TEMP ("webview2-sdk-" + $sdkVersion + ".zip")
            $url = "https://api.nuget.org/v3-flatcontainer/microsoft.web.webview2/$sdkVersion/microsoft.web.webview2.$sdkVersion.nupkg"
            Write-Host "[host] 下载 WebView2 SDK $sdkVersion ..."
            Invoke-WebRequest -Uri $url -OutFile $zip -UseBasicParsing
            if (Test-Path $ext) { Remove-Item $ext -Recurse -Force }
            Expand-Archive -LiteralPath $zip -DestinationPath $ext -Force
        }
        $sdk = $ext
    }
    Copy-Item (Join-Path $sdk "lib\net462\Microsoft.Web.WebView2.Core.dll") $out -Force
    Copy-Item (Join-Path $sdk "lib\net462\Microsoft.Web.WebView2.WinForms.dll") $out -Force
    Copy-Item (Join-Path $sdk "runtimes\win-x64\native\WebView2Loader.dll") $out -Force
}

$csc = Join-Path $env:WINDIR "Microsoft.NET\Framework64\v4.0.30319\csc.exe"
if (-not (Test-Path $csc)) {
    $csc = Join-Path $env:WINDIR "Microsoft.NET\Framework\v4.0.30319\csc.exe"
}
if (-not (Test-Path $csc)) {
    throw "找不到 .NET Framework 4.x 的 csc.exe；请安装 .NET Framework 4.8 或 Visual Studio Build Tools"
}

$exe = Join-Path $out "VacShell.exe"
$cscArgs = @(
    "/nologo",
    "/target:winexe",
    "/platform:x64",
    "/optimize+",
    "/out:$exe",
    "/r:System.dll",
    "/r:System.Core.dll",
    "/r:System.Drawing.dll",
    "/r:System.Windows.Forms.dll",
    "/r:$core",
    "/r:$winforms",
    "/res:$ico,app.ico",
    "/win32icon:$ico",
    $cs
)
Write-Host "[host] 编译 VacShell.cs ..."
& $csc @cscArgs
if ($LASTEXITCODE -ne 0) { throw "csc 编译失败" }
if (-not (Test-Path $exe)) { throw "未生成 $exe" }
Write-Host ("[host] 完成：{0}（{1:N0} 字节）" -f $exe, (Get-Item $exe).Length)
