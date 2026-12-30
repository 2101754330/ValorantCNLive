# ValorantCNLive · 无畏契约国服「同局全员战绩」

**一个开箱即用的 Windows 桌面小工具：对局时自动识别当前这局的 10 名玩家，一页看全蓝红双方的段位、KD、ACS、胜率、近期战绩和本局英雄。**

![platform](https://img.shields.io/badge/platform-Windows%2010%20%2F%2011-0078D4)
![python](https://img.shields.io/badge/python-3.12%20%7C%203.13-3776AB)
![license](https://img.shields.io/badge/license-MIT-green)
![release](https://img.shields.io/badge/release-v1.0.7-orange)

![界面预览](assets/preview.png)

## 功能特性

- **一页到底**：上方是 **蓝方（我方）** 和 **红方（对手）** 两张卡片，各 5 人；每行显示 玩家 / 车队与重点标签 / 段位 / 等级 / 场均 KD / 场均 ACS / 胜率 / 近期战绩，卡片右上角给出双方 均 KD、均 ACS。
- **车队识别与重点标签**：自动识别同队近期共享 `partyId` 的组队车队（标出 **双排 / 三排 / 四排 / 五排**，同队多组双排以不同颜色与 `A/B` 区分，悬停可看同车队友）；并自动标注 **炸鱼**（低等级 + 高 KD/ACS 疑似小号）、**大哥**（赛季核心输出）与 **连胜 / 连败** 状态，扫一眼抓住关键对手。
- **本局英雄**：每行第二行最前面用胶囊标出这名玩家**这一局实际使用的英雄**，后面跟着 爆头率 / 回合均伤 / 击杀·死亡·助攻 / 生涯常用特工。
  - 首选数据桥对游戏客户端自身选人/对局匹配接口（`/pregame/v1/matches/<id>[/(select|lock)/<agent>]`、`/core-game/v1/matches/<id>`）的只读抓包：按本局 `matchId` 精确对应官方 `CharacterID` 与分队，队友、组队好友和对手都能标注，抓包更新后自动刷新；
  - 抓包不可用时，其次用日志中的本局 `matchId` 在 WeGame 近期战绩里精确匹配同场记录（无 `matchId` 时退回时间窗聚类），再退回 `ShooterGame.log` 线索（敌方显示名、`spawned=<代号>_PC_C`、自己锁定英雄），查不到就留空，不拿常用特工冒充；
  - 同队英雄唯一（按 自己锁定 > 抓包 > 同场战绩 > 日志线索 占用），不会把下一局英雄混进来，也不会出现一队两个相同英雄。
- **详情面板**：鼠标往下滚，点上面任意一名玩家，详情卡片即更新为他的 本局英雄（含本局 K/D/A、胜负、比分、国服中文地图名）、等级与段位、六项赛季数据（精准区分真实 K/D 与 KDA）、击杀/死亡/助攻占比条、常用特工（生涯前 5）以及最近对局明细（中文地图名 + 所用英雄）。
- **一键复制**：每行右侧有两个按钮 —— ⚡ 复制简版一行，复制图标复制该玩家的完整数据。
  - 简版示例：`夜航星#1024 不死鸟 未定级 KD 3.12 P80 ACS 398 4场4胜 2 级`（格式：`昵称 本局英雄 段位 KD 两位小数 P胜率 ACS取整 场次胜场 等级 级`）
- **对局进行中近乎秒出**：每 0.5 秒做一次轻量文件状态检查（几乎零 CPU），进入选人或切入对局瞬间即刻开始查询；内置 8 分钟本机短期缓存，从选人切进对局或连打多局时自己、组队好友与已查玩家 0ms 复用，只查询新面孔（如只查 5 名新对手，请求直接减半）；`/__agent_cmd` 使用异步长轮询，WeGame 缩在后台被游戏遮挡时也能毫秒级响应指令。
- **精致的无边框圆角窗口**：逐像素抗锯齿的细描边 + 柔和外投影，支持高 DPI（125%/150%+）自适应缩放，四角平滑无毛边；顶栏空白处可拖动，右上角 – 最小化 / × 关闭。自绘应用图标（深色圆角方块 + 蓝红双色 V）。
- **只读查询、白名单解密、用完即还原**：不改游戏、不注入游戏进程、不读游戏内存；代理仅监听 `127.0.0.1` 且只对 WeGame 与游戏匹配域名启用白名单 TLS 解密，本机其他软件（如豆包、飞书、浏览器等）全部直连透传；断开或退出时自动还原系统代理（含 PAC 脚本）与临时证书。

![详情面板预览](assets/preview-detail.png)

## 快速开始

### 方式一：直接下载 exe（推荐，什么都不用装）

1. 到本仓库的 [Releases](../../releases) 页面下载最新版 `ValorantCNLive.exe`（约 27 MB，已内置 Python、mitmproxy 与注入脚本）。
2. 双击运行（首次可能被 SmartScreen 拦一下：点「更多信息」→「仍要运行」，因为没有购买代码签名证书，属正常）。
3. 点 **连接数据源** → 切到 WeGame 的「无畏契约」页面，点页面左上角的 **↻** 刷新一次 → 几秒后自动出表。

> 前提：WeGame 已登录，打开过「无畏契约」页（左侧「最近在玩」里点一下），并且本机已经进入过一局对局（选人阶段开始即可）。
> exe 只依赖 Win10 / Win11 自带的 WebView2 运行时（装过新版 Edge 就有）与 PowerShell；没有 WebView2 时会自动退回系统 Edge 的 `--app` 窗口。单文件即可分享给别人，无需携带其它任何文件。

### 方式二：源码运行

需要 Python **3.12 或 3.13**（mitmproxy 12 要求 ≥ 3.12；官网安装时请勾选 `Add python.exe to PATH`）。

```powershell
# 1. 一次性安装运行环境（会在 %LOCALAPPDATA%\ValorantCNLive\venv 创建虚拟环境并安装 mitmproxy==12.3.2）
.\install.bat

# 2. 启动程序
.\run.bat
```

不连网也能看界面效果（使用匿名演示数据）：

```powershell
.\run.bat --demo demo\demo_result.json
```

## 使用步骤

1. 双击 `ValorantCNLive.exe`（或 `run.bat`），弹出无边框圆角窗口「同局全员战绩」。
2. 点 **连接数据源**。
3. 窗口顶部出现黄色提示：切到 **WeGame → 无畏契约** 页面，点左上角 **↻** 刷新一次（只需一次；页面里被临时注入一段桥接脚本，用 WeGame 自己的登录态去请求战绩接口）。
4. 几秒后自动出表。之后日志里出现新的一局名单会自动触发（0.5 秒级检测 + 短期缓存复用已查玩家），也可随时点 **刷新数据** 强制全量重查。
5. 用完点 **断开并还原**（或直接关窗口 / 退出）：代理、证书、后台进程全部自动还原。窗口会保留最后一次结果（同时存在 `%LOCALAPPDATA%\ValorantCNLive\last_result.json`）。

### 推荐节奏（对局进行中查）

1. **启动游戏之前**（推荐）：先打开程序 → 点「连接数据源」→ 在 WeGame 页点一次 ↻ → 出现「已连接 ✓」，再启动无畏契约。这样游戏客户端的选人/对局接口流量也会经过本机代理，选人阶段就能实时拿到全员准确英雄（虚幻引擎仅在启动时读取一次系统代理）。
2. **进选人阶段**：程序每 0.5 秒轻量检查日志与抓包，先出「自己 + 组队好友 + 队友」5 行；约 1 分钟后 5 名对手一出现，已查的 5 名队友直接走本机缓存，仅查 5 名新对手即可补齐完整 10 行。
3. **对局中想看**：`Alt+Tab` 切出来看即可（建议游戏用「窗口化全屏 / 无边框」）。最小化挂机打一整局也不会自动退出；看完点「断开并还原」可继续安心打，已查到的数据留在窗口里。
4. **开局后才想起来连**：对局中切出来，点「连接数据源」→ WeGame 页面点一下 ↻ → 等几秒出表（此时依然可以查全员战绩与日志/战绩英雄）。

注意事项：

- 查到的都是**生涯历史数据**（本赛季场次、胜率、KD、ACS、最近对局等），不是本局实时战绩。
- 选人阶段前约 1 分钟只有 5 人（自己 + 4 名队友），属正常；对手那批 subject 在选人倒计时末段才写入日志。
- 若 WeGame 窗口被别的窗口完全盖住很久，页面里的注入脚本可能被系统降频，自动刷新变慢：把 WeGame 窗口露出来几秒，或点一次「刷新数据」。
- 名单以日志里最近一次进入选人阶段（`Loopstate changed from MENUS to PREGAME`）为分界，不会混进上一局的人；没有选人记录的日志（如训练场、人机）则退回取末尾最近 10 个不重复 subject。

## 原理

```
ShooterGame.log  ──(Subject had empty display name. <uuid>)──▶  本局 10 个 subject
        (…\VALORANT\live\ShooterGame\Saved\Logs\ShooterGame.log)
WeGame 无畏契约助手页 (www.wegame.com.cn/helper/valorant/*)
        └─ mitmproxy 在 HTML 响应里注入 <script src="/__agent.js">
              └─ __agent.js 保持异步长轮询 /__agent_cmd?wait=1（有任务毫秒级唤醒），用页面自己的 Cookie 同源 8 路并发 fetch 批量请求
                     接口：ValProxy/GetSeasons（会话缓存）、ValBattle/GetRoleInfo、
                           ValBattle/GetBattleReport、ValBattle/GetRecentBattles
              └─ 结果 POST /__agent_sink → 落盘 → Python 解析 → 本地 HTTP 服务 → 圆角窗口渲染
```

- **窗口**：`VacShell.exe`（C# WinForms + WebView2）无边框圆角宿主，按系统 DPI 自动缩放，加载本机 `127.0.0.1` 上的页面；没有 WebView2 时退回系统 Edge `--app`，再没有则用默认浏览器。
- **日志解析**：以最近一次进入选人为界，取之后的 subject 与精确 `matchId`；自己优先取日志中的 `self_subject`（避免多号切换串人），选人阶段即可补回组队好友。
- **段位表**：Tier 3-5 黑铁 / 6-8 青铜 / 9-11 白银 / 12-14 黄金 / 15-17 铂金 / 18-20 钻石 / 21-23 超凡 / 24-26 神话 / 27 源能战魂；显示 `tier - base + 1`。
- **数据含义**：场次 / 胜率 / 真实 K/D（`kills / deaths`）/ KDA / ACS / 爆头率 / 回合均伤（`damageAvg`）/ 击杀死亡助攻全部来自 `GetBattleReport` 本赛季（省去冗余 `GetRadarInfo` 请求，单轮查询提速约 25%）。

更详细的模块说明见 [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)。

## 程序对系统做的临时改动（全部自动还原）

| 改动 | 什么时候做 | 什么时候还原 |
|---|---|---|
| 启动 `mitmdump`（仅绑定 `127.0.0.1:8080`，端口被其他软件占用时自动改用空闲端口）+ 域名白名单解密 | 点「连接数据源」时 | 点断开 / 退出 / 关窗口 / 进程被杀（下次启动时清残留） |
| 注册表系统代理：ProxyEnable=1、ProxyServer=127.0.0.1:<port>、临时移除 PAC `AutoConfigURL`、ProxyOverride 加内网白名单 | 点「连接数据源」时（先把原值快照到 `config.json`） | 同上，按快照写回原值并通知系统刷新 |
| 用户 Root 证书（`certutil -user -addstore Root`，mitmproxy 临时 CA） | 点「连接数据源」时 | 同上，按证书 SHA-1 指纹删除注册表项 |
| 运行数据目录 `%LOCALAPPDATA%\ValorantCNLive\` | 首次运行 | 保留（卸载时直接删该目录即可） |

> 代理开启期间，仅 `wegame.com.cn` 与游戏匹配域名 `*-glz-*.val.qq.com` 会被解密，本机其他所有 HTTPS 应用直接 TCP 透传，不会触发证书冲突。**不查时仍建议断开**，不要长期开着。

## 目录结构

```
ValorantCNLive-github/
├─ ValorantCNLive.py          主程序（界面 HTML、桥管理、日志监视、接口查询、--demo / --selftest）
├─ bridge_addon.py            mitmproxy 注入脚本（/__agent.js、cmd/sink 文件通信）
├─ install.bat                一次性安装源码运行环境
├─ run.bat                    源码方式启动
├─ shell\                     无边框圆角窗口宿主 VacShell.exe + WebView2 运行库（3 个 DLL）
├─ host\
│  ├─ VacShell.cs             窗口宿主源码（C# / WinForms / WebView2）
│  ├─ app.ico                 应用图标（多尺寸 ico）
│  └─ build_host.ps1          编译窗口宿主（缺 DLL 时自动从 NuGet 下载 WebView2 SDK）
├─ assets\
│  ├─ app-icon.png            应用图标 256px 预览
│  ├─ preview.png             首屏预览（匿名演示数据）
│  └─ preview-detail.png      详情面板预览（匿名演示数据）
├─ demo\
│  └─ demo_result.json        匿名演示数据（10 名虚构玩家，纯本地展示）
├─ docs\
│  ├─ PUBLISH_TO_GITHUB.md    从零发布到 GitHub 的保姆级教程（含 Releases 发布）
│  ├─ ARCHITECTURE.md         架构与关键实现说明
│  └─ PRIVACY.md              隐私与数据说明
├─ scripts\
│  └─ first_push.ps1          首次推送到 GitHub 的辅助脚本
├─ .github\
│  ├─ workflows\ci.yml        语法检查 CI
│  └─ ISSUE_TEMPLATE\         Issue 模板
├─ ValorantCNLive.spec        PyInstaller 打包配置
├─ build.ps1                  一键打包单文件 exe → dist\ValorantCNLive.exe
├─ requirements.txt           运行依赖（mitmproxy==12.3.2）
├─ requirements-dev.txt       额外打包依赖（pyinstaller==6.22.3）
├─ CHANGELOG.md / CONTRIBUTING.md / SECURITY.md
├─ LICENSE                    MIT
└─ README.md
```

## 从源码构建

### 1. 源码运行

见上文「方式二：源码运行」。

### 2. 重新编译窗口宿主（可选）

仓库已包含编译好的 `shell\VacShell.exe` 与 WebView2 运行库，一般无需重编。改过 `host\VacShell.cs` 或图标后：

```powershell
.\host\build_host.ps1
```

需要 .NET Framework 4.x 自带的 `csc.exe`（Win10/11 默认已有）。如果 `shell\` 下缺少 WebView2 的 DLL，脚本会自动从 NuGet 下载 `Microsoft.Web.WebView2 1.0.2592.51` 并提取，也可以用 `-SdkDir` 指定本地已解压的 SDK。

### 3. 重新打包单文件 exe

```powershell
.\build.ps1
```

脚本会创建 `.venv-build` 虚拟环境并安装 `requirements-dev.txt`，再按 `ValorantCNLive.spec` 打包，产物在 `dist\ValorantCNLive.exe`，同时打印大小与 SHA-256。也可以用 `-Python <解释器路径>` 复用已经装好依赖的 Python 3.12/3.13 环境，或用 `-SkipHost` 跳过宿主检查。

## 常见问题

- **点「连接数据源」后一直提示「等待 WeGame 页面刷新…」**：确认 WeGame 当前停在无畏契约页面、点的是页面左上角 ↻；300 秒超时会在顶部红色横幅给出完整提示，再点一次「连接数据源」即可。若提示「对局名单 0 人」，说明日志里还没有本局记录（先进入一局）。
- **提示未安装运行环境**：先双击 `install.bat`。
- **提示「日志里最近一局名单 0 人」/ 找不到日志**：点窗口右上角 **「选择日志…」** 手动选 `…\VALORANT\live\ShooterGame\Saved\Logs\ShooterGame.log`（可在 WeGame 里右键无畏契约 → 目录，再顺着找 `live\ShooterGame\Saved\Logs`）。路径会记到 `config.json`。
- **提示「启动数据桥失败（[WinError 2] 系统找不到指定的文件）」**：多为 exe 运行期间被移动、改名或删除。程序启动时会把自身缓存到 `%LOCALAPPDATA%\ValorantCNLive\runner\`，数据桥子进程始终使用这份缓存副本；若仍出现，请确认 `runner` 目录未被安全软件拦截，然后重新双击打开程序。
- **界面没弹出来**：看 `%LOCALAPPDATA%\ValorantCNLive\ui_error.log`；若 `webview2\shell_err.txt` 有内容说明 WebView2 宿主启动失败（会自动改用 Edge 窗口），也可以命令行运行 `venv\Scripts\python.exe ValorantCNLive.py` 查看报错。
- **每台机器首次连接会弹 UAC / 证书提示**：属正常，它要往「当前用户」的受信任根证书里临时加一张 mitmproxy 证书，用完自动删除。
- **杀毒 / 安全软件拦截「修改系统代理」或「安装根证书」**：允许即可；不想用时点「断开并还原」。
- **代理没还原**：重新打开程序点一次「断开并还原」，或手动到 系统设置 → 代理 关掉 `127.0.0.1:8080`（程序启动时也会自动清残留）。
- **部分玩家显示「未定级」**：当前幕未打定级赛，接口只返回未定级，属正常。
- **无界面自检**：`venv\Scripts\python.exe ValorantCNLive.py --selftest` —— 起桥 → 等你点 WeGame 刷新 → 打印 10 人表 → 还原。

## 隐私与声明

- 数据全部来自 WeGame 国服无畏契约助手自己的接口，**只读查询**；不修改游戏、不注入游戏进程、不读游戏内存（只读国服客户端自己写的 `ShooterGame.log`）。
- 代码里没有任何只属于某台机器的内容（没有账号、token、机器码），每个人用的都是他自己的 WeGame 登录态；查到的数据只落在本机 `%LOCALAPPDATA%\ValorantCNLive\`。
- 接口依赖 WeGame 页面登录态，因此需要 WeGame 已登录并打开无畏契约页；若官方调整接口字段，需要同步修改 `query_all()` 里的解析。
- 本工具与 Riot Games、腾讯、WeGame 均无关联，仅供个人学习与查询自己的对局信息使用；请遵守相关服务条款，不要用于骚扰、歧视或其他不当用途。

详见 [docs/PRIVACY.md](docs/PRIVACY.md)。

## 发布与贡献

- 想把这个项目发布到 GitHub？跟着 [docs/PUBLISH_TO_GITHUB.md](docs/PUBLISH_TO_GITHUB.md) 一步步做即可（从安装 Git 到打 Release）。
- 欢迎提 Issue 和 PR，提交前请看 [CONTRIBUTING.md](CONTRIBUTING.md)；安全问题请按 [SECURITY.md](SECURITY.md) 处理。

## 许可证

[MIT](LICENSE) © 2026 2101754330
