# 架构与实现说明

## 总览

```
┌───────────────────────────── 本机 Windows 进程 ─────────────────────────────┐
│                                                                             │
│  ValorantCNLive.py（主程序 / PyInstaller 单文件 exe 或 venv python）        │
│   ├─ 读 ShooterGame.log：定位最近一局，提取 10 个 subject                   │
│   ├─ 管理 mitmdump 子进程（127.0.0.1:8080 内部端口，加 bridge_addon.py）    │
│   ├─ 临时设置系统代理 + 用户根证书，断开时按快照还原                        │
│   ├─ 读取 runtime\sink.jsonl，解析并聚合数据                                │
│   └─ 起本地 HTTP 服务，把 HTML 界面交给窗口宿主显示                         │
│                                                                             │
│  mitmdump（内置 mitmproxy 12.3.2）                                          │
│   └─ bridge_addon.py：在 WeGame 无畏契约助手页 HTML 注入 /__agent.js        │
│                                                                             │
│  VacShell.exe（shell\，C# WinForms + WebView2）                             │
│   └─ 无边框圆角窗口、拖动、最小化/关闭、加载 http://127.0.0.1:<port>       │
│      （没有 WebView2 时退回 Edge --app，再退回默认浏览器）                  │
└─────────────────────────────────────────────────────────────────────────────┘
```

## 数据流

1. **名单从哪里来**：国服客户端会把当前对局信息写入 `ShooterGame.log`。程序以最近一次 `Loopstate changed from MENUS to PREGAME`（进入选人阶段）为分界，提取之后出现的 `Subject had empty display name. <uuid>`，得到队友与对手共 9 个 subject；再通过 `GetRoleInfo` 把自己的 subject 补在最前面，组成蓝方（前 4 个 + 自己）与红方（后 5 个）。
2. **为什么需要本地网桥**：WeGame 无畏契约助手的战绩接口需要页面登录态（Cookie）。程序不接触账号密码，而是临时起一个只监听本机的 mitmproxy，在助手页 HTML 里注入 `/__agent.js`；脚本每 0.7 秒轮询 `/__agent_cmd`，用页面自己的 Cookie 同源 `fetch` 批量调用接口，再把结果 `POST /__agent_sink` 落盘到 `runtime\sink.jsonl`。
3. **调用的接口**：`ValProxy/GetSeasons`、`ValBattle/GetRoleInfo`、`ValBattle/GetBattleReport`、`ValCareerData/GetRadarInfo`、`ValBattle/GetRecentBattles`（全部只读）。
4. **本局英雄**：
   - 优先在 `GetRecentBattles` 里找「本局结束时间 dtEventTime 全员一致」的场次（`_pick_match_key` / `_battle_key` 聚类，至少 3 人共享且不早于 `pregame_local` 才认），取每人的英雄 ID 映射为中文名；
   - 否则退回日志线索 `log_match_info()`：敌方显示名直接是英雄名（按最近 subject 归属）、`Connection restored player=… spawned=<代号>_PC_C` 的代号映射、自己的锁定英雄；
   - 仍无法确定就留空，不拿「常用特工」冒充本局英雄。
5. **界面渲染**：主程序起一个本地 HTTP 服务返回内嵌的 HTML/CSS/JS，`VacShell.exe`（WebView2）加载它；每行右侧 ⚡ 按钮复制简版一行（`playerBrief`），复制图标按钮复制完整数据（`playerText`）。

## 关键模块（ValorantCNLive.py）

| 模块 / 函数 | 职责 |
|---|---|
| `AGENT_NAMES` / `CODENAME_CN` | 英雄 UUID → 中文名；英雄代号（如 `_PC_C` 前缀）→ 中文名 |
| 日志监视 | 每 3 秒检查 `ShooterGame.log` 是否有新对局名单，变化则自动重查 |
| `log_match_info()` | 从日志里提取本局可确定的英雄线索 |
| `Bridge` | 管理 mitmdump 子进程、cmd/sink 文件通信、批量查询与结果聚合 |
| `Bridge.query_all(subjects, progress, log_info)` | 串行/批量拉取 10 人数据并解析成界面所需结构 |
| `WebApp.boot()` | 解析 `--demo` / `--selftest` 等参数，选择演示数据或真实流程，启动本地 HTTP 服务与窗口宿主 |
| `ensure_runner()` | 冻结 exe 运行时把自身缓存到 `runner\` 目录，避免 exe 被移动/改名后子进程找不到文件（WinError 2） |

## 窗口宿主（host/VacShell.cs）

- 无边框（`FormBorderStyle.None`）+ 自绘圆角区域，逐像素抗锯齿描边与柔和外投影，避免四角毛边。
- 顶栏空白区域可按住拖动，右上角自绘最小化 / 关闭按钮；窗口图标从内嵌资源 `app.ico` 加载。
- 启动 WebView2 并把数据目录指到 `%LOCALAPPDATA%\ValorantCNLive\webview2`；加载本地页面后写 `shell_ok.txt` 供主程序判断宿主是否就绪。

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
| `runtime\` | `cmd.json` / `sink.jsonl` / `agent_seen.txt` 等桥通信文件 |
| `webview2\`、`edge_profile\` | 窗口宿主数据目录 |
| `config.json` | 系统代理原值快照与自定义日志路径 |
| `last_result.json` | 最近一次查询结果（断开后界面继续展示） |
| `ui_error.log` / `mitm.out.log` / `mitm.err.log` | 排错日志 |
