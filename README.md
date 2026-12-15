# ZzzCode

**ZzzCode** 是一个 macOS 和 Windows 本地定时工具，用来在指定时间向已有的本地 Codex 对话提交事先写好的指令。

> 我先睡了，剩下的交给你。

## 项目背景

使用 Codex 做项目时，经常在工作进行到一半时遇到额度用完，可以选择等待额度重置、接其它模型继续使用等等方法继续工作。Codex 原有的对话定时任务通常需要在额度耗尽前，请 Codex 提前创建；如果额度突然用完，就无法再通过对话临时安排后续任务。额度重置有时要等到凌晨，为了继续项目，用户可能不得不熬夜或设置闹钟，如果你不想浪费凌晨的额度重置机会，或许可以试试用ZzzCode插件预制好指令，设定时间，自动发送给codex。

ZzzCode 的想法很简单：即使 Codex 的额度已经用完，也可以先在本机选好项目和对话，写下下一条指令并设定执行时间。等到时间到了，由电脑尝试继续原来的对话，让人可以安心休息，第二天再查看结果。

## 功能

- 从本机 Codex 会话中选择项目和对话。
- 创建一次性定时任务；查看状态和日志，取消等待中的任务。
- 把失败任务的指令重新载入，检查后安排新的时间。
- 使用 macOS LaunchAgent 或 Windows 任务计划程序在后台检查到期任务；创建任务不需要请求模型。

## 环境要求

- macOS 或 Windows 10/11，已安装并登录的 Codex 桌面应用及其 CLI。
- **Windows 版本为实验版**：目前手边没有 Windows 电脑，尚未进行 Windows 真机测试。欢迎试用并通过 [GitHub Issues](https://github.com/ht2740130747-cpu/CWT/issues) 反馈。
- Python 3.9 或更高版本，以及 Tk 8.6 或更高版本。Windows 启动脚本需要 Python Launcher（`py`）。可从 [python.org](https://www.python.org/downloads/) 安装 Python。
- 目前仅支持本机 Codex 会话；远程主机和普通 ChatGPT 对话不受支持。

## 使用方法

1. 下载项目并解压到固定目录。macOS 双击 `打开CWT.command`（如果被阻止，请右键选择“打开”）；Windows 双击 `Start-CWT-Windows.bat`。Windows 上请先安装包含 Tkinter 和 Python Launcher 的 Python。
2. 从下拉列表选择目标项目和对话，输入本机日期时间及要发送的指令。
3. 点击“创建定时任务”。首次创建时会为当前用户安装 macOS LaunchAgent 或 Windows 计划任务 `CWT-Scheduler`。确认创建成功后可以关闭 ZzzCode 窗口；不要移动或删除项目目录。
4. **若目标对话被 Codex 桌面应用或其他 Codex 进程占用，CLI 会因写入冲突而失败。** 在执行时间之前，保存工作并完全退出占用该对话的应用。
5. 让电脑保持开机、登录、联网并避免休眠。之后重新打开 ZzzCode 查看状态和日志，并检查原对话中的结果。

建议首次使用时设置几分钟后的无害测试任务。程序会按约一分钟的间隔检查到期任务，多个任务依次执行；不保证准点。睡眠、关机或退出登录可能延迟任务，恢复后才尝试。ZzzCode 不会自动唤醒电脑，也不保证额度已经恢复。

## 权限和数据

后台任务通过 `codex exec resume` 运行，使用 `workspace-write` 沙箱并设置命令审批为 `never`。这允许 Codex 在项目工作区内修改文件并运行沙箱允许的命令，无需逐次确认。系统文件访问、网络、其他应用权限和 Codex 配置仍可能限制操作或要求人工处理；不要把不可信指令安排为无人值守任务。

macOS 首次访问桌面、文稿等文件夹时可能要求授权。Windows 上首次使用 Codex CLI、Windows 沙箱或受保护文件夹也可能需要设置或授权；建议在前台先完成 Codex 登录和初始化。请提前检查“系统设置 → 隐私与安全性 → 文件与文件夹”中的权限。不同进程可能需要单独授权。

任务数据库和运行日志在 macOS 保存在 `~/Library/Application Support/Codex Scheduler/`，在 Windows 保存在 `%LOCALAPPDATA%\CWT`，可能含指令与执行输出；请勿公开这些数据。后台任务使用当前用户的 Codex 登录状态。发生错误或中断时，先检查原对话和日志，再决定是否重新发送，以免重复执行。

## 卸载

macOS 在终端执行：

```sh
launchctl bootout "gui/$(id -u)" "$HOME/Library/LaunchAgents/local.codex.thread-scheduler.plist"
rm "$HOME/Library/LaunchAgents/local.codex.thread-scheduler.plist"
```

Windows 在命令提示符执行 `schtasks /Delete /TN CWT-Scheduler /F`。不再需要记录时，可手动删除 macOS 的 `~/Library/Application Support/Codex Scheduler/` 或 Windows 的 `%LOCALAPPDATA%\CWT`。卸载不撤销已经开始的任务。
## 首次打开权限
如果从 GitHub 下载或克隆后无法双击打开启动脚本，请先在项目目录中运行 `chmod +x 打开CWT.command`，然后再双击启动。也可以在终端运行 `bash 打开CWT.command`。
## 后续更新计划

以下功能尚未实现：

- **更多模型选择**：计划支持为定时任务选择更多可用模型。

- **连续任务**：根据定时任务的执行结果和 Codex 的回应，按预设目标或规则继续生成并发送后续指令，支持设置停止条件。
- **失败后重试**：任务执行失败时，按可配置的间隔和次数再次发送或重试，并记录每次结果。对于发送结果不确定的情况，先核对原对话，避免重复执行。

## Windows 试用反馈

Windows 版本为适配版本，**开发者目前没有 Windows 电脑，尚未进行 Windows 真机测试**，欢迎使用 Windows 的朋友在非重要项目上试用，并在 [Issues](https://github.com/ht2740130747-cpu/CWT/issues) 反馈 Windows 版本、Python 和 Codex 版本、操作步骤及错误信息（请先移除个人路径、指令、账号信息和日志中的敏感内容）。

Windows 计划任务仅在创建它的用户登录时运行，需保持电脑唤醒和联网；不保证休眠、关机、注销或未授权时按时执行。若找不到 Codex，可将环境变量 `CODEX_SCHEDULER_CLI` 设置为可执行的 `codex.exe` 完整路径，再重启 ZzzCode；不保证所有桌面版打包路径均可从外部直接运行。
