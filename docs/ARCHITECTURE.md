# 架构与实现说明

## 总览

```
┌───────────────────────────── 本机 Windows 进程 ─────────────────────────────┐
│                                                                             │
│  ValorantCNLive.py（主程序 / PyInstaller 单文件 exe 或 venv python）        │
│   ├─ 读 ShooterGame.log：智能倒查最近一局，提取 10 个 subject 与 matchId    │
│   ├─ 管理 mitmdump 子进程（仅绑定 127.0.0.1 + 白名单域名解密，端口冲突自换）│
│   ├─ 临时设置系统代理（含 PAC 快照）+ 用户根证书，断开时按快照还原          │
│   ├─ 读取 runtime\sink.jsonl，解析并聚合数据                                │
│   └─ 起本地 HTTP 服务（增量状态轮询），把 HTML 界面交给窗口宿主显示         │
│                                                                             │
│  mitmdump（内置 mitmproxy 12.3.2）                                          │
│   └─ bridge_addon.py：仅在 WeGame 无畏契约助手页 HTML 注入 /__agent.js；    │
│      同时只读保存游戏客户端自身选人/对局匹配接口返回的 Subject→英雄/分队    │
│                                                                             │
│  VacShell.exe（shell\，C# WinForms + WebView2）                             │
│   └─ DPI 自适应无边框圆角窗口、拖动、最小化/关闭、--ppid 父进程存活监控     │
│      （没有 WebView2 时退回 Edge --app，再退回默认浏览器）                  │
└─────────────────────────────────────────────────────────────────────────────┘
```

## 数据流

1. **名单从哪里来**：国服客户端会把当前对局信息写入 `ShooterGame.log`。程序从文件尾按块倒查最近一次 `Loopstate changed from MENUS to PREGAME`（保留前 4MB 上下文），提取本局唯一 `matchId`、地图名与之后出现的 `Subject had empty display name. <uuid>`；连续撞到同一批对手时，补充切入对局前后（-3s~+12s）的在线状态日志 `No name found for incoming presence <uuid>` / `Notified to update friend ...'s presence`。组队好友在选人阶段起即从选人前的 `MMR_FetchPlayer` 补回；自己优先取日志里的 `self_subject`（避免多号切换串人）。`bridge_addon.py` 抓到的 `match_live.json` 含官方分队与全员名单时优先覆盖日志启发式。
2. **为什么需要本地网桥**：WeGame 无畏契约助手的战绩接口需要页面登录态（Cookie）。程序不接触账号密码，而是临时起一个仅绑定 `127.0.0.1` 的 mitmproxy（并用 `--allow-hosts` 仅对 `wegame.com.cn` 与 `*-glz-*.val.qq.com` 启用白名单解密，其余应用直连透传），仅在无畏契约助手页 HTML 里注入 `/__agent.js`；脚本通过异步长轮询 `/__agent_cmd?wait=1`（挂起最长 12 秒，有任务 80ms 内唤醒，服务端防重复派发并在重载时自动释放旧挂起），8 路并发同源请求接口，结果 `POST /__agent_sink` 落盘到 `runtime\sink.jsonl`。
3. **调用的接口与短期缓存**：`ValProxy/GetSeasons`（会话内缓存 6 小时）、`ValBattle/GetRoleInfo`、`ValBattle/GetBattleReport`（含 `damageAvg` 回合均伤，无需额外调用 `GetRadarInfo`）、`ValBattle/GetRecentBattles`（全部只读）；全部子请求逐项校验并支持 2 轮精准单条补重。完整成功返回的玩家原始响应会在内存短期缓存 8 分钟（自动刷新时仅查新面孔，手动点「刷新数据」时强制全量重查）。
4. **本局英雄**：
   - 首选数据桥对游戏客户端自身接口 `/pregame/v1/matches/<id>[/(select|lock)/<agent>]`、`/core-game/v1/matches/<id>` 的**只读抓包**（不修改游戏请求头）：把响应里的玩家 `Subject` 与官方 `CharacterID`、`TeamID` 合并写入 `runtime\match_live.json`（不把 `core-game` 降级回 `pregame`）；`load_live_match()` 优先按本局 `matchId` 精确校验，并按 `CharacterID` 映射成中文英雄名；
   - 抓包不可用时，其次用日志提取的 `matchId` 精确匹配 `GetRecentBattles` 中的同场记录（无 `matchId` 时才退回 `dtEventTime` 同场聚类）；
   - 再退回日志线索 `log_match_info()`：敌方显示名直接是英雄名、忽略大小写匹配的 `spawned=<代号>_PC_C`、自己锁定的英雄；
   - 仍无法确定就留空，不拿「常用特工」冒充本局英雄；
   - 同队英雄唯一：按「自己锁定 > 抓包 > WeGame 同场战绩 > 日志线索」依次占用，后来者若与队友撞了同一个英雄就留空，绝不显示重复英雄。
5. **界面渲染**：主程序起一个本地 HTTP 服务返回内嵌的 HTML/CSS/JS，`VacShell.exe`（WebView2）加载它；`/api/state?v=<fetched_at>` 增量返回，精准区分真实 `K/D` 与 `KDA`，地图名自动映射为国服官方中文名；每行右侧 ⚡ 复制简版一行，复制图标复制完整数据。

## 关键模块（ValorantCNLive.py）

| 模块 / 函数 | 职责 |
|---|---|
| `AGENT_NAMES` / `CODENAME_CN` / `MAP_NAMES` | 英雄 UUID、内部代号（忽略大小写）与地图代号 → 国服中文名 |
| 日志监视 | 每 0.5 秒检查 `ShooterGame.log` 与 `match_live.json` 的 `os.stat` 是否有变化；采用按块倒查最近 `PREGAME` 的智能窗口读取，名单不变时零请求内存补齐英雄/地图 |
| `log_match_info()` | 从日志提取本局名单、分队、`matchId`、地图名与可确定的英雄线索 |
| `load_live_match()` | 按 `matchId`（回退时间窗）读取并校验 `runtime\match_live.json`，返回 `subject -> {agent, team, ally}` |
| `Bridge` | 管理 mitmdump（回环绑定、白名单解密、空闲端口自动回退、日志轮转）、cmd/sink 通信、8 分钟玩家短期缓存、逐项重试与车队/重点标签聚合；退出时 `taskkill /T /F` 清理进程树 |
| `Bridge.query_all(subjects, ..., force_refresh=False)` | 缓存当前幕与已查玩家、并发拉取新面孔接口（失败 2 轮精准补重、支持即时取消），优先抓包与精确 `matchId` 匹配，聚合同队 `partyId` 车队并生成重点标签 |
| `WebApp` / `_acquire_single_instance()` | 单实例互斥锁、带会话代数与锁的防竞态状态机、按 `VacShell.exe` 子进程句柄判断退出（最小化不误杀） |
| `ensure_runner()` | 冻结 exe 运行时把自身缓存到 `runner\` 目录，避免 exe 被移动/改名后子进程找不到文件（WinError 2） |

## 窗口宿主（host/VacShell.cs）

- 无边框（`FormBorderStyle.None`）+ 自绘圆角区域，逐像素抗锯齿描边与柔和外投影，按系统 DPI 自动缩放并限制在屏幕工作区内；Win10 最小化时同步隐藏外框。
- 顶栏空白区域可按住拖动，右上角自绘最小化 / 关闭按钮；窗口图标从内嵌资源 `app.ico` 加载。
- 接受 `--ppid` 监测父进程退出（零空 TCP 线程开销）；加载本地页面后写 `shell_ok.txt` 供主程序判断宿主是否就绪。

## 构建

- **窗口宿主**：`host\build_host.ps1` 用 .NET Framework 4.x 的 `csc.exe` 编译 `host\VacShell.cs`，引用 `shell\` 下的 WebView2 托管 DLL，内嵌 `host\app.ico`；缺少 DLL 时自动从 NuGet 拉取 `Microsoft.Web.WebView2 1.0.2592.51`。
- **主程序 exe**：`build.ps1` 调 PyInstaller 按 `ValorantCNLive.spec` 打包单文件；spec 里附带 `bridge_addon.py`、`shell\`、mitmproxy 数据与元数据、`aioquic` 子模块、`pydivert` 与 `mitmproxy_rs` 的原生依赖，图标用 `host\app.ico`。

## 运行期目录

`%LOCALAPPDATA%\ValorantCNLive\`：

| 路径 | 内容 |
|---|---|
| `venv\` | 源码方式安装的运行环境 |
| `runner\` | 冻结 exe 的自身副本（供数据桥子进程使用） |
| `mitmconf\` | mitmproxy 的 CA 证书与私钥（不要把此目录分享给别人） |
| `runtime\` | `cmd.json` / `sink.jsonl` / `agent_seen.txt` / `match_live.json` 等桥通信与本局抓包文件 |
| `webview2\`、`edge_profile\` | 窗口宿主数据目录 |
| `config.json` | 系统代理原值快照与自定义日志路径 |
| `last_result.json` | 最近一次查询结果（断开后界面继续展示） |
| `ui_error.log` / `mitm.out.log` / `mitm.err.log` | 排错日志 |
