# 参与贡献

感谢你愿意改进 ValorantCNLive！

## 提交 Issue

- 先搜索已有 Issue，避免重复。
- 用仓库自带的 Bug 反馈模板，写清：系统版本、使用 exe 还是源码、复现步骤、实际结果与预期结果；有截图更好（**请先打码昵称、账号等个人信息**）。
- 涉及接口字段变化时，可附上脱敏后的响应片段。

## 提交 Pull Request

1. Fork 本仓库并新建分支，例如 `fix/xxx` 或 `feat/xxx`。
2. 保持改动聚焦，一次 PR 只做一件事；提交信息用简短的中文或英文说明改了什么、为什么。
3. 改动后至少确认：
   ```powershell
   python -m py_compile ValorantCNLive.py bridge_addon.py
   .\run.bat --demo demo\demo_result.json
   ```
   （后者应能正常弹出窗口并显示匿名演示数据。）
4. 若改动了 `host\VacShell.cs`，请重新运行 `.\host\build_host.ps1` 并提交更新后的 `shell\VacShell.exe`。
5. 若改动了界面，请同时更新 `assets\preview.png` / `assets\preview-detail.png`，截图请使用 `demo\demo_result.json` 的匿名数据。

## 代码风格

- 保持 Python 单文件主程序的结构，不做与当前问题无关的重构。
- 不要把任何账号、Cookie、token、真实玩家昵称、本机绝对路径写进代码或截图。
- 新功能请尽量在 `--demo` 模式下可预览。
