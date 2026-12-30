# 隐私与数据说明

## 程序读取了什么

- **`ShooterGame.log`**：国服无畏契约客户端自己写入的日志文件（只读）。程序从中读取当前对局的玩家 subject（一串匿名标识）、对局阶段切换记录，以及与英雄相关的日志线索。
- **游戏客户端自身发出的选人/对局匹配接口响应**：连接期间本机 mitmproxy 仅对 `*-glz-*.val.qq.com` 只读转发游戏客户端原本就发出的 `/pregame/v1/matches/<id>[/(select|lock)/<agent>]`、`/core-game/v1/matches/<id>` 请求，把响应中的玩家 Subject、英雄 CharacterID、队伍标识保存到本机 `runtime\match_live.json`（不修改请求头/响应、不重放、不保存登录令牌或 Cookie）。断开后代理关闭，不再抓取。
- **WeGame 无畏契约助手页面的接口返回**：通过临时注入页面的 `/__agent.js`，用使用者自己的 WeGame 页面登录态同源请求助手页本就展示的生涯数据（段位、等级、KD、ACS、胜率、近期对局、本局英雄等）。

程序不读取游戏内存、不注入游戏进程、不修改游戏文件，也不接触 WeGame 账号、密码或 Cookie 内容（Cookie 只在 WeGame 页面内部由浏览器自身使用）。

## 数据去了哪里

- 所有查询结果只写入本机 `%LOCALAPPDATA%\ValorantCNLive\`（`runtime\`、`last_result.json` 等）。
- 程序不包含任何统计、上报、遥测、自动更新或远程日志；不会把任何数据发送给作者或第三方。
- 仓库里不带任何真实玩家数据：`demo\demo_result.json` 是 10 名虚构玩家的匿名演示数据，`assets\preview*.png` 也是用它渲染的截图。

## 系统上的临时改动

连接数据源期间：

1. 启动 `mitmdump`，仅绑定 `127.0.0.1:8080`（仅本机回环可访问；若 8080 被其他软件占用则自动改用空闲本机端口），并通过 `--allow-hosts` 仅对 `wegame.com.cn` 与 `*-glz-*.val.qq.com` 启用 TLS 解密，其余所有软件与网站全部直接 TCP 透传。
2. 把系统代理临时指向 `127.0.0.1:<port>`，原值（含 PAC `AutoConfigURL`）先快照到 `config.json`；`ProxyOverride` 里加入内网与本机地址白名单，这些地址不走代理。
3. 往当前用户的受信任根证书里临时添加 mitmproxy 的 CA 证书（用于解密 WeGame 无畏契约助手页 HTML 响应以注入脚本）。

点「断开并还原」、退出或关闭窗口时，程序按快照写回代理设置（含 PAC 脚本）并删除临时证书；若进程被强制结束，下次启动时也会自动清理残留。

> 代理开启期间，仅白名单域名会被解密，其他 HTTPS 软件直接 TCP 透传，不会触发证书锁定报错。**不查战绩时仍建议断开**，不要长期保持连接。

## 分享与发布注意事项

- 只分发 `ValorantCNLive.exe` 或本仓库源码即可，**不要**把 `%LOCALAPPDATA%\ValorantCNLive\` 目录打包给别人（里面有证书私钥与运行环境）。
- 截图、Issue 里请打码真实玩家昵称与个人标识。
- 本项目与 Riot Games、腾讯、WeGame 均无关联；数据来自 WeGame 助手页面自身接口，仅供查询自己所在对局的信息，请遵守相关服务条款。
