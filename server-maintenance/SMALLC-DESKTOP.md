# Windows 小C快捷入口

仓库根目录提供两个 Windows 批处理入口，使用入口文件所在目录定位脚本，不依赖启动时的工作目录：

| 入口 | 实际调用 |
| --- | --- |
| `打开小C.cmd` | `pwsh -NoProfile -File .private/smallc-web/open.ps1` |
| `小C高级验证.cmd` | `pwsh -NoProfile -File .private/smallc-web/verify.ps1` |

需要安装 PowerShell 7，并让 `pwsh` 可从命令行找到。底层脚本失败时窗口会暂停，便于查看错误。

这两个文件是本机已有工具的启动入口。`.private/smallc-web/` 属于 Git 忽略目录；另一台电脑拉取后仍需在本机配置对应的可信脚本及其私有设置。Git 不分发这些脚本、账号会话、凭据或验证码。缺少对应文件时，入口会报错，不能据此判断 QQ 账号状态。

Codex 收到“小c掉线”“重登小c”等请求时，仍按根目录 AGENTS.md 优先调用 `server-maintenance/smallc-login.ps1`。恢复成功以服务器权威配置中的账号身份及实际在线结果为准。

本次仅静态核对两个启动文件的路径引用、参数及失败处理，确认本机对应脚本存在；未执行登录、打开浏览器或高级验证，也未修改服务器。
