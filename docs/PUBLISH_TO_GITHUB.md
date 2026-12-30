# 把 ValorantCNLive 发布到 GitHub（保姆级教程）

这个文件夹（`ValorantCNLive-github`）已经整理成可以直接发布的仓库：代码、文档、许可证、构建脚本、CI、Issue 模板都齐了。你只需要按下面步骤把它推到 GitHub，再把打包好的 exe 挂到 Releases。

> 先记住 GitHub 开源的固定套路：**仓库（代码 + 文档 + LICENSE）** + **Releases（给普通用户下载的 exe）**。
> exe 不要提交进仓库（27 MB 的大二进制不适合进 Git 历史，而且每次更新都会把仓库撑大），放在 Releases 里最规范。

---

## 0. 发布前检查

仓库里已经有的东西：

| 文件 | 作用 |
|---|---|
| `README.md` | 项目门面：介绍、预览图、使用步骤、原理、FAQ |
| `LICENSE` | MIT 协议，别人可以自由使用、修改、转载（保留署名） |
| `.gitignore` | 防止把 `dist/`、`build/`、`.venv/`、`__pycache__`、运行日志、本地数据提交上去 |
| `.gitattributes` | 统一换行符，`.bat` / `.ps1` 用 CRLF，图片 / DLL / exe 按二进制处理 |
| `CHANGELOG.md` | 版本更新记录（v1.0.0） |
| `CONTRIBUTING.md` / `SECURITY.md` | 贡献指南与安全问题说明 |
| `requirements.txt` / `requirements-dev.txt` | 依赖版本锁定（mitmproxy 12.3.2 / pyinstaller 6.22.3） |
| `ValorantCNLive.spec` + `build.ps1` | 一条命令重新打包 exe |
| `host/build_host.ps1` | 一条命令重新编译圆角窗口宿主 `VacShell.exe` |
| `demo/demo_result.json` | 匿名演示数据（10 名虚构玩家），不连网也能看界面 |
| `assets/` | 应用图标、两张匿名预览图 |
| `.github/workflows/ci.yml` | 每次 push 自动做 Python 语法检查 |
| `.github/ISSUE_TEMPLATE/bug_report.md` | 别人提 Bug 时的填写模板 |
| `docs/` | 发布教程（本文）、架构说明、隐私说明 |

两个可选的小修改（不改也能发）：

- **署名**：`LICENSE` 第一行版权人与 `README.md` 末尾已写为你的 GitHub 账号 `2101754330`，以后想改昵称直接改这两处即可。
- **仓库名**：默认 `ValorantCNLive`，与下面命令一致；想用别的名字时，把命令里的 `ValorantCNLive` 都替换掉即可。

`README.md` 里「Releases」链接用了相对路径，推到 GitHub 后会自动指向你仓库的 Releases 页；发布完 Release 之后点一下确认能跳转就行。

---

## 1. 准备一个 GitHub 账号

1. 打开 <https://github.com> 注册（用户名会出现在仓库地址里，例如 `https://github.com/你的用户名/ValorantCNLive`）。
2. 国内网络如果打不开或很慢，这是网络问题，需要自己用加速/代理手段解决，和仓库内容无关。
3. 建议顺手开启双重验证（右上角头像 → Settings → Password and authentication），并记住你的 GitHub 邮箱。

---

## 2. 上传方式三选一

### 方案 A：Git 命令行（推荐，后续更新最方便）

#### A-1 安装 Git for Windows

1. 打开 <https://git-scm.com/download/win> 下载 64 位安装包。
2. 一路 Next 用默认选项装完（默认编辑器选什么都行）。
3. **关掉再重新打开** PowerShell，输入下面命令能看到版本号即成功：

```powershell
git --version
```

#### A-2 设置提交身份（每台电脑只需一次）

```powershell
git config --global user.name "你的名字或GitHub昵称"
git config --global user.email "你的邮箱"
```

> 不想暴露真实邮箱：到 GitHub 头像 → Settings → Emails 勾选 *Keep my email addresses private*，页面上会显示一个 `数字+用户名@users.noreply.github.com` 形式的专用邮箱，填它即可。

#### A-3 在本仓库里初始化并提交

打开 `ValorantCNLive-github` 文件夹，在地址栏输入 `powershell` 回车（或右键「在终端中打开」），然后逐行执行：

```powershell
git init
git symbolic-ref HEAD refs/heads/main
git add -A
git commit -m "feat: ValorantCNLive v1.0.0 - initial release"
```

检查一下确实有提交：

```powershell
git log --oneline
```

应该能看到一行 `feat: ValorantCNLive v1.0.0 - initial release`。

> 也可以直接用仓库里的脚本完成 A-3 和 A-5 的「绑定 + 推送」：
> ```powershell
> .\scripts\first_push.ps1 -GitHubUser 你的GitHub用户名 -AuthorName "你的名字" -AuthorEmail "你的邮箱"
> ```
> 下面 A-4 的网页建仓库仍然要手动做一次。

#### A-4 在 GitHub 网页新建空仓库

1. 登录 GitHub，点右上角 **+** → **New repository**。
2. **Repository name** 填：`ValorantCNLive`
3. **Description** 填（可选，显示在仓库标题下方）：
   `无畏契约国服同局全员战绩 · 单文件桌面工具（读取 ShooterGame.log + WeGame 助手接口，只读查询）`
4. 选择 **Public**（开源公开）。
5. **下面三个选项全部不要勾**：Add a README file、Add .gitignore、Choose a license —— 因为本地仓库已经有了，勾了会冲突。
6. 点 **Create repository**，看到空仓库引导页即可。

#### A-5 绑定远程仓库并推送

```powershell
git remote add origin https://github.com/你的GitHub用户名/ValorantCNLive.git
git push -u origin main
```

- 第一次 push 会弹窗要求登录 GitHub：按提示在浏览器里点授权（Git Credential Manager 会帮你记住，之后不用再登）。
- 如果要求输入密码：**GitHub 早已不支持账号密码推送**，密码处要填 Personal Access Token。生成方法：GitHub 头像 → Settings → Developer settings → Personal access tokens → Tokens (classic) → Generate new token (classic) → 勾选 `repo` → 生成后复制 `ghp_…` 填进密码框（只显示一次，自己保存好）。
- 推送成功后会看到类似 `Branch 'main' set up to track 'origin/main'.` 的输出。

刷新 `https://github.com/你的GitHub用户名/ValorantCNLive`，能看到代码和 README 渲染出来的预览图，就成功了。

---

### 方案 B：GitHub Desktop（不想敲命令）

1. 下载安装 [GitHub Desktop](https://desktop.github.com/)，登录你的 GitHub 账号。
2. 菜单 **File → Add local repository…**，选择 `ValorantCNLive-github` 文件夹。
   - 如果提示这不是一个 Git 仓库，点提示里的 **create a repository**，Name 填 `ValorantCNLive`，Local path 选它的上一级目录，然后确认。
3. 左下角填提交说明 `feat: ValorantCNLive v1.0.0 - initial release`，点 **Commit to main**。
4. 点上方 **Publish repository**，Name 保持 `ValorantCNLive`，**取消勾选** *Keep this code private*，点 Publish。
5. 完成后到网页查看。

---

### 方案 C：纯网页上传（最省事，适合只用一次）

1. GitHub 右上角 **+ → New repository**，名称 `ValorantCNLive`，选 Public，**可以勾 Add a README file**（网页上传需要仓库非空，或直接创建空仓库后点 *uploading an existing file* 也可以），点 Create。
2. 在仓库页点 **Add file → Upload files**。
3. 打开本地 `ValorantCNLive-github` 文件夹，**全选里面的所有文件和文件夹**（不要选到上一层文件夹本身，也不要把 `dist`、`build`、`.venv-build`、`__pycache__` 拖进去）→ 拖进网页的上传区域。
   - 网页上传会保留文件夹层级；`shell`、`host`、`assets`、`docs`、`demo`、`scripts`、`.github` 都要拖进去。
   - `.github` 文件夹在某些系统里默认隐藏；Windows 在资源管理器「查看」里勾选「隐藏的项目」就能看到。
4. 底部 Commit changes 说明填 `feat: ValorantCNLive v1.0.0 - initial release`，点 **Commit changes**。
5. 以后更新代码仍需网页逐个上传覆盖，比较麻烦，建议长期还是用方案 A 或 B。

---

## 3. 发布 Release（把 exe 放上来给别人下载）

1. 先准备好 exe：如果手头就是最新的 `ValorantCNLive.exe` 可以直接用；想从仓库源码重新打一份，在仓库目录运行 `.\build.ps1`，产物在 `dist\ValorantCNLive.exe`。
2. 打开仓库页面，右侧 **Releases** → **Create a new release**（或直接访问 `https://github.com/你的用户名/ValorantCNLive/releases/new`）。
3. **Choose a tag**：输入 `v1.0.0`，点击下面出现的 **Create new tag: v1.0.0 on publish**。
4. **Target**：保持 `main`。
5. **Release title**：`v1.0.0 · 首个公开版本`
6. **Describe this release**：把 `CHANGELOG.md` 里 v1.0.0 的内容复制进去即可。
7. **Attach binaries**：把 `ValorantCNLive.exe` 拖进「Attach binaries by dropping them here」框里，等进度条走完（约 27 MB，单文件 GitHub 上限 2 GB）。
8. 点绿色按钮 **Publish release**。
9. 回到仓库首页，README 里「[Releases](../../releases)」链接应能打开并看到 `ValorantCNLive.exe` 可下载。

> 每次发新版：改 `CHANGELOG.md` 加一段，打新 tag（如 `v1.0.1`），创建新 Release 上传新 exe 即可。不要删旧 Release，方便别人回退版本。

---

## 4. 完善仓库信息（About）

仓库首页右侧齿轮图标 **⚙**：

- **Description**：`无畏契约国服同局全员战绩 · 单文件桌面工具（读取 ShooterGame.log + WeGame 助手接口，只读查询）`
- **Website**：留空即可。
- **Topics**（回车逐个添加，方便别人搜到）：
  `valorant` `valorant-cn` `wegame` `python` `pyinstaller` `webview2` `windows` `desktop-app` `gaming-tool`

`README.md` 顶部的徽章（platform / python / license / release）是 shields.io 的静态图，打开页面即可显示，不需要额外配置。

---

## 5. 后续日常更新流程

```powershell
# 1) 改代码 / 改文档后查看改了什么
git status
git diff

# 2) 提交并推送
git add -A
git commit -m "fix: 修复某某问题"
git push
```

- 改过 `host\VacShell.cs` 或图标：先 `.\host\build_host.ps1`，把新的 `shell\VacShell.exe` 一起提交。
- 改了界面或想更新预览图：用匿名演示数据截图（`run.bat --demo demo\demo_result.json`），替换 `assets\preview.png` 和 `assets\preview-detail.png`。
- 发新版：改 `CHANGELOG.md` → `.\build.ps1` → 新 tag（`v1.0.1`）→ Release 上传新 exe。
- 每次 `git push` 后，GitHub Actions 的 **CI** 会自动跑一遍语法检查，绿色勾表示通过。

---

## 6. 常见问题

**`git` 不是内部或外部命令**
没装 Git 或装完没重开终端。按 A-1 安装后重开 PowerShell；装完仍不行就重启电脑。

**`git push` 报 403 / Authentication failed**
没有登录或用了账号密码。重新执行 `git push -u origin main` 按弹窗在浏览器授权；或生成 Personal Access Token 当密码用（见 A-5）。如果之前保存过错误凭据：控制面板 → 凭据管理器 → Windows 凭据 → 找到 `git:https://github.com` 删除后重试。

**`remote origin already exists`**
已经绑定过远程地址，改用 `git remote set-url origin https://github.com/你的用户名/ValorantCNLive.git`。

**网页建仓库时不小心勾了 README / .gitignore / LICENSE**
推送会被拒绝（远端有你本地没有的提交）。最省事：删掉这个空仓库重新建一个（Settings 最底下 Danger Zone → Delete this repository），这次什么选项都不勾。

**`Failed to connect to github.com` / `RPC failed` / 超时**
网络问题。换时间段重试、检查代理；大仓库可用 `git config --global http.postBuffer 524288000` 调大缓冲。

**README 里图片不显示**
确认 `assets/preview.png`、`assets/preview-detail.png`、`assets/app-icon.png` 都已上传，且路径大小写一致（`assets/` 小写）。

**LICENSE 里想换成自己的昵称**
把 `LICENSE` 第一行 `Copyright (c) 2026 ValorantCNLive` 改成 `Copyright (c) 2026 你的昵称`，并把 `README.md` 末尾 `© 2026 ValorantCNLive` 同步修改，提交推送即可。

**仓库里有没有不该上传的东西？**
`.gitignore` 已排除 `dist/`、`build/`、`.venv/`、`.venv-build/`、`__pycache__/`、`*.log`、`last_result.json`、`config.json`、`webview2/` 等运行期文件；`demo/demo_result.json` 是纯虚构的演示数据，可以公开。

**如何删除仓库或改为私有？**
仓库 Settings → 最底部 Danger Zone：Change visibility 可改私有，Delete this repository 可删除（需输入仓库名确认）。删除前想清楚，删除不可恢复。

---

## 7. 发布检查清单

- [x] `LICENSE` 版权人已署名 `2101754330`
- [ ] GitHub 上新建空仓库：Public、未勾选 README / .gitignore / License
- [ ] 已 `git push`，网页能看到全部文件与 README 预览图
- [ ] 已创建 Release `v1.0.0` 并上传 `ValorantCNLive.exe`
- [ ] 首页 About 的 Description 与 Topics 已填
- [ ] CI 检查通过（仓库页 Actions 有绿色 ✓）
- [ ] 用无痕窗口打开仓库首页，点一遍 README 里的 Releases 链接与图片确认正常
