#Requires -Version 5.1
<#
.SYNOPSIS
    首次推送到 GitHub 的辅助脚本（需要本机已安装 Git for Windows）。

.DESCRIPTION
    先在 GitHub 网页上手动新建一个空的公开仓库（不要勾选 README / .gitignore / License），
    然后在仓库根目录运行：

        .\scripts\first_push.ps1 -GitHubUser 你的GitHub用户名 -AuthorName "你的名字" -AuthorEmail "你的邮箱"

    脚本会：git init（main 分支）→ 提交全部文件 → 绑定 origin → 首次 push。
    之后再更新代码，直接使用 git add / git commit / git push 即可。
#>
param(
    [Parameter(Mandatory = $true)][string]$GitHubUser,
    [string]$RepoName = "ValorantCNLive",
    [string]$AuthorName = "",
    [string]$AuthorEmail = ""
)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

$gitCmd = Get-Command git -ErrorAction SilentlyContinue
if (-not $gitCmd) {
    Write-Host "未检测到 git。请先安装 Git for Windows：https://git-scm.com/download/win"
    Write-Host "装好后重新打开 PowerShell，再运行本脚本。"
    exit 1
}

if (-not (Test-Path (Join-Path $root ".git"))) {
    & git init
    & git symbolic-ref HEAD refs/heads/main
}
if ($AuthorName) { & git config user.name $AuthorName }
if ($AuthorEmail) { & git config user.email $AuthorEmail }
$cn = & git config user.name
$ce = & git config user.email
if (-not $cn -or -not $ce) {
    throw "git 提交身份未设置：请带上 -AuthorName 和 -AuthorEmail 重新运行"
}

& git add -A
if ($LASTEXITCODE -ne 0) { throw "git add 失败" }
$pending = & git status --porcelain
if ($pending) {
    & git commit -m "feat: ValorantCNLive v1.0.0 - initial release"
    if ($LASTEXITCODE -ne 0) { throw "git commit 失败" }
}

$remotes = @(& git remote)
if ($remotes -notcontains "origin") {
    & git remote add origin "https://github.com/$GitHubUser/$RepoName.git"
    if ($LASTEXITCODE -ne 0) { throw "git remote add 失败" }
}

Write-Host "即将推送到 https://github.com/$GitHubUser/$RepoName.git （首次 push 会弹出登录窗口）"
& git push -u origin main
if ($LASTEXITCODE -ne 0) { throw "git push 失败：确认已在 GitHub 网页新建空仓库 $RepoName，并完成登录" }
Write-Host "完成！打开 https://github.com/$GitHubUser/$RepoName 查看仓库。"
