# 降噪助手

Windows 本地音频与视频降噪工具，支持独立处理素材，也支持通过 DaVinci Resolve 脚本处理时间线音频。降噪在本机完成；使用链接下载时，软件会连接你提供的站点。

## 下载

[下载 Windows x64 单文件版](https://github.com/zy2589/jiangzao-zhushou-1/releases/latest/download/DenoiseAssistant-Windows-x64.exe) · [SHA-256 校验文件](https://github.com/zy2589/jiangzao-zhushou-1/releases/latest/download/DenoiseAssistant-Windows-x64.exe.sha256)

## DaVinci Resolve 时间线降噪

1. 打开 Resolve 项目并启动新版 `dist\降噪助手.exe`。
2. 在 Resolve 中选择 **工作区 → 脚本 → Utility → 降噪助手**。菜单只安装中文入口；后台监听器会打开软件并连接当前时间线。
3. 选择要处理的音轨，调整统一降噪强度，然后点击 **生成降噪并添加到 DaVinci**。本地素材处理也共用此强度。

结果会放到所选音轨的下一条音轨（例如 A1 写入 A2），并对齐原音轨位置；原音轨保持不变。成功状态显示在助手窗口内，不弹出完成对话框。Resolve 脚本支持免费版内运行。首次安装或脚本更新后，如果菜单没有刷新，请重启 Resolve。

助手窗口按屏幕可用高度保持约 9:16 比例，自动调整字号和文字换行，尽量完整显示时间线、专业降噪和本地素材模块。

Resolve 的临时导出和保留成品分别存放在：

```text
%LOCALAPPDATA%\DenoiseAssistant\Cache\DaVinciResolve
%LOCALAPPDATA%\DenoiseAssistant\Cache\Retained
```

临时文件超过 7 天自动清理，已写入时间线的成品会保留。缓存目录使用 ASCII 路径，避免 Resolve 将中文导出路径转换成乱码。需要关闭或重新启用 Windows 登录时的后台监听器，可运行 `降噪助手.exe --remove-watcher` 或 `降噪助手.exe --enable-watcher`。

## 本地素材降噪

将音频或视频拖入素材列表，或点击 **添加素材**。视频保留原画面并替换音轨，音频输出为 `_降噪.wav`，结果保存在素材所在目录。DeepFilterNet 在本机运行；降噪上限默认 75 dB，0 dB 表示不降噪，值越高降噪越强，也可能削弱轻声。

软件也可下载直链或 yt-dlp 支持的公开视频链接，再进行本地降噪。下载文件保存在：

```text
%USERPROFILE%\Downloads\降噪助手下载
```

链接下载需要联网，登录限制、地区限制、站点变化或平台保护可能导致失败。

## 单文件版

双击 `dist\降噪助手.exe` 启动。程序在首次启动时将运行文件解压到 `%LOCALAPPDATA%\DenoiseAssistant\Runtime`，之后从该缓存启动。安装包会在解压前检查嵌入内容的 SHA-256 校验值。

在 Windows x64 构建环境中，确保 `ffmpeg.exe`、`ffprobe.exe` 位于 `PATH`，然后运行：

```powershell
python -m pip install pyinstaller
python build_onefile.py
```

构建需要网络连接，以便下载固定版本的 yt-dlp 和 Deno；构建脚本会校验各自的 SHA-256。FFmpeg 使用构建机提供的版本。该程序包较大；当前 FFmpeg 构建使用 GPLv3 许可，分发时需一并提供适用的许可和源码材料，详见[第三方组件说明](THIRD_PARTY_NOTICES.md)。

## 源码版

双击 `start_assistant.vbs` 启动源码版。需要 Windows、Python 3.13、Tkinter、FFmpeg 和 FFprobe。平台网页下载需要 yt-dlp；构建安装包时会自动下载并打包 yt-dlp 与 Deno。

用户设置保存在 `%APPDATA%\DenoiseAssistant\settings.json`。脚本安装到 DaVinci Resolve 的 `Support\Fusion\Scripts\Utility` 目录。详细安全检查结果见[安全审核报告](SECURITY_AUDIT.md)。
