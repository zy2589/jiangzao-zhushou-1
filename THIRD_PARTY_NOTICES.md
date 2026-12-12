# 第三方组件

## DeepFilterNet

- 项目：Rikorose/DeepFilterNet
- 版本：v0.5.6，Windows x86_64 和 macOS Apple Silicon / Intel 命令行程序
- 文件：Windows `tools/deep-filter.exe`；macOS 构建时从官方发布页下载对应架构的 `deep-filter`。
- 来源：[官方 GitHub Release](https://github.com/Rikorose/DeepFilterNet/releases/tag/v0.5.6)
- 许可：项目采用 Apache-2.0 或 MIT 双许可，详见[上游许可证](https://github.com/Rikorose/DeepFilterNet/blob/main/LICENSE)。
- Windows x64 SHA-256：`75E11FA16445F560CB6B021521DDB89E89270D13B83089705D98776F58FD7915`。上游没有为 macOS CLI 发布校验和，构建固定使用 v0.5.6 的官方发布资产。

## FFmpeg

常规源码运行会调用系统中的 FFmpeg。Windows 单文件 EXE 会把构建环境提供的 `ffmpeg.exe` 和 `ffprobe.exe` 一并嵌入；GitHub 构建固定安装 Gyan.dev FFmpeg 9.0.2 essentials build。该构建按 [Gyan.dev 构建说明](https://www.gyan.dev/ffmpeg/builds/)标注为 GPLv3，FFmpeg 项目源码版本为 [946fcce07b](https://github.com/FFmpeg/FFmpeg/commit/946fcce07b)。发布 Windows 单文件 EXE 时应一并提供适用的对应源码与许可证材料。macOS 发布包不包含 FFmpeg；用户需自行安装 FFmpeg 与 FFprobe。

## yt-dlp

- 项目： [yt-dlp/yt-dlp](https://github.com/yt-dlp/yt-dlp)
- 版本：2026.10.26，官方 Windows x64 独立程序 `yt-dlp.exe` 和 macOS 独立程序 `yt-dlp_macos`。
- 来源：[官方 GitHub Release](https://github.com/yt-dlp/yt-dlp/releases/tag/2026.10.26)
- SHA-256：`f5389d3698ecde4ef06f4e6b1ce0294fe9ac1396228c8990b8d3416d6d177a7d`
- macOS 文件 SHA-256：`0f922c15ccc0b83eefa1c8bc9104e434318c4bf16e408e1ee93b7745a6efe0aa`
- 许可：Unlicense；该独立程序还包含其他第三方组件的许可文本。完整许可汇总随 EXE 放在 `licenses/yt-dlp-THIRD_PARTY_LICENSES.txt`。
- 上游文件：[LICENSE](https://github.com/yt-dlp/yt-dlp/blob/2026.10.26/LICENSE)、[第三方许可汇总](https://github.com/yt-dlp/yt-dlp/blob/2026.10.26/THIRD_PARTY_LICENSES.txt)。

## Deno

- 项目：[denoland/deno](https://github.com/denoland/deno)
- 版本：2.9.8，作为 yt-dlp 网页解析的 JavaScript 运行时。
- 来源：[官方 GitHub Release](https://github.com/denoland/deno/releases/tag/v2.9.8)。Windows x64 压缩包 SHA-256：`cba84b26e0df5ae7f74fc66b86a95b866872a86292ebd84fa1e959927edd93bf`；macOS Apple Silicon：`9f0bf660393da2eaff044cdc7444cb08c73f235849b61d224d825a194ce7c98e`；macOS Intel：`4b2f5edd2639b7470f034238b321d7002d8dfb4726d8558f52c17afac370eb2c`。
- 许可：MIT，随 EXE 附带 `licenses/deno-LICENSE.txt`。

## TkinterDnD2

- 项目：[Eliav2/tkinterdnd2](https://github.com/Eliav2/tkinterdnd2)，基于 pmgagne/tkinterdnd2 的维护分支
- 版本：0.6.4
- 文件：`vendor_new/tkinterdnd2/`
- 用途：接收文件管理器拖入的本地音频和视频文件；所含原生库包括 Windows、macOS 和 Linux 架构。
- 许可：MIT，随附于 `vendor_new/tkinterdnd2-0.6.4.dist-info/licenses/LICENSE`。

## PyInstaller

Windows EXE 和 macOS 应用包均使用 PyInstaller 打包。PyInstaller 使用 GPL-2.0-or-later 与 Bootloader Exception；详见[官方许可说明](https://pyinstaller.org/en/stable/license.html)。
