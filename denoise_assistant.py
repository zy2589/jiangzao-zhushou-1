from __future__ import annotations

import base64
import json
import mimetypes
import os
import queue
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import webbrowser
import wave
import zlib
from pathlib import Path
from typing import Callable

from resolve_bridge import ResolveBridge, ResolveBridgeError

APP_NAME = "降噪助手"
APP_DIR = Path(__file__).resolve().parent
SOFTWARE_DIR = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else APP_DIR
if sys.platform == "win32":
    APP_DATA_ROOT = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
    CONFIG_ROOT = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
elif sys.platform == "darwin":
    APP_DATA_ROOT = Path.home() / "Library" / "Application Support"
    CONFIG_ROOT = APP_DATA_ROOT
else:
    APP_DATA_ROOT = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
    CONFIG_ROOT = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
APP_DATA_DIR = APP_DATA_ROOT / "DenoiseAssistant"
APP_CACHE_DIR = APP_DATA_DIR / "Cache"
VENDOR_DIR = APP_DIR / "vendor_new"
if str(VENDOR_DIR) not in sys.path:
    sys.path.insert(0, str(VENDOR_DIR))

import tkinter as tk
from tkinter import filedialog, font as tkfont, messagebox, ttk
from tkinterdnd2 import DND_FILES, TkinterDnD

CONFIG_DIR = CONFIG_ROOT / "DenoiseAssistant"
CONFIG_FILE = CONFIG_DIR / "settings.json"
VIDEO_EXTS = {".mp4", ".mov", ".m4v", ".mkv", ".avi", ".webm", ".mts", ".m2ts", ".ts", ".mxf", ".mpeg", ".mpg", ".wmv", ".3gp"}
AUDIO_EXTS = {".wav", ".wave", ".mp3", ".m4a", ".aac", ".flac", ".ogg", ".opus", ".wma", ".aiff", ".aif", ".mka"}
MEDIA_EXTS = VIDEO_EXTS | AUDIO_EXTS


class RoundedButton(tk.Canvas):
    """A compact, keyboard accessible rounded button rendered by Tk Canvas."""

    _image_cache: dict[tuple[int, int, int, str], tk.PhotoImage] = {}

    def __init__(self, parent: tk.Widget, text: str, command: Callable,
                 button_bg: str, primary_bg: str, primary: bool = False, compact: bool = False):
        self._text = text
        self._command = command
        self._base_color = primary_bg if primary else button_bg
        self._primary = primary
        self._base_bg = parent.cget("bg")
        self._font = ("Microsoft YaHei UI", 9, "bold" if primary else "normal")
        self._font_measure = tkfont.Font(parent, font=self._font)
        self._width = max(30 if compact else 70,
                          self._font_measure.measure(text) + (12 if compact else 18))
        self._height = 24 if compact else 30
        self._enabled = True
        self._hovered = False
        self._pressed = False
        self._active_tab = False
        super().__init__(parent, width=self._width, height=self._height, bg=self._base_bg,
                         highlightthickness=0, bd=0, relief="flat",
                         cursor="hand2", takefocus=True)
        self.bind("<Configure>", lambda _event: self._draw())
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<ButtonPress-1>", self._on_press)
        self.bind("<ButtonRelease-1>", self._on_release)
        self.bind("<Return>", self._on_key_activate)
        self.bind("<space>", self._on_key_activate)
        self.bind("<FocusIn>", lambda _event: self._draw())
        self.bind("<FocusOut>", lambda _event: self._draw())
        self._draw()

    def configure(self, cnf=None, **kwargs):
        if isinstance(cnf, dict):
            kwargs = {**cnf, **kwargs}
            cnf = None
        state = kwargs.pop("state", None)
        if state is not None:
            self._enabled = str(state).lower() != "disabled"
            self.configure(cursor="hand2" if self._enabled else "arrow")
        result = super().configure(cnf, **kwargs)
        self._draw()
        return result

    config = configure

    def set_active(self, active: bool) -> None:
        self._active_tab = active
        self._draw()

    def _draw(self) -> None:
        if not self.winfo_exists():
            return
        self.delete("all")
        width = max(self.winfo_width(), self._width, 1)
        height = self._height
        # Keep a restrained radius so compact buttons stay rounded rectangles.
        radius = min(10, width // 2, height // 2)
        color = "#414141" if not self._enabled else self._base_color
        if self._enabled and self._pressed:
            color = "#111111"
        elif self._enabled and self._hovered:
            color = "#4a4a4a" if self._primary else "#353535"
        cache_key = (width, height, radius, color)
        image = self._image_cache.get(cache_key)
        if image is None:
            png_data = self._rounded_button_png(width, height, radius, color)
            image = tk.PhotoImage(master=self, data=png_data, format="png")
            self._image_cache[cache_key] = image
        self._image = image
        self.create_image(0, 0, image=image, anchor="nw")
        text_color = "#ffffff" if self._enabled else "#d0d0d0"
        self.create_text(width / 2, height / 2 - (1 if self._active_tab else 0),
                         text=self._text, fill=text_color, font=self._font)
        if self._active_tab:
            underline_half = min(width / 4, max(18, len(self._text) * 5.2))
            self.create_line(width / 2 - underline_half, height - 5,
                             width / 2 + underline_half, height - 5,
                             fill="#ffffff", width=2, capstyle="round")

    @staticmethod
    def _rounded_button_png(width: int, height: int, radius: int, color: str) -> str:
        """Render an antialiased transparent rounded rectangle using supersampling."""
        scale = 8
        rgb = bytes.fromhex(color.lstrip("#"))
        raw = bytearray()
        offsets = tuple((index + 0.5) / scale for index in range(scale))
        for y in range(height):
            row = bytearray((0,))  # PNG filter: None
            for x in range(width):
                coverage = 0
                for oy in offsets:
                    py = y + oy
                    cy = min(max(py, radius), height - radius)
                    for ox in offsets:
                        px = x + ox
                        cx = min(max(px, radius), width - radius)
                        if (px - cx) ** 2 + (py - cy) ** 2 <= radius ** 2:
                            coverage += 1
                alpha = (coverage * 255 + (scale * scale // 2)) // (scale * scale)
                row.extend((*rgb, alpha))
            raw.extend(row)

        def chunk(kind: bytes, data: bytes) -> bytes:
            return (struct.pack(">I", len(data)) + kind + data
                    + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF))

        header = struct.pack(">2I5B", width, height, 8, 6, 0, 0, 0)
        png_data = (b"\x89PNG\r\n\x1a\n"
                    + chunk(b"IHDR", header)
                    + chunk(b"IDAT", zlib.compress(bytes(raw), 6))
                    + chunk(b"IEND", b""))
        return base64.b64encode(png_data).decode("ascii")

    @staticmethod
    def _strength_thumb_png(size: int = 24) -> str:
        """Antialiased white slider thumb with a restrained gray rim and shadow."""
        scale = 8
        center = size / 2
        outer_radius = 8.5
        inner_radius = 6.6
        shadow_radius = 9.0
        offsets = tuple((index + 0.5) / scale for index in range(scale))
        raw = bytearray()
        for y in range(size):
            row = bytearray((0,))
            for x in range(size):
                red = green = blue = alpha = 0
                for oy in offsets:
                    py = y + oy
                    for ox in offsets:
                        px = x + ox
                        distance = (px - center) ** 2 + (py - center) ** 2
                        shadow_distance = (px - center) ** 2 + (py - center - 1.2) ** 2
                        if distance <= inner_radius ** 2:
                            sample = (255, 255, 255, 255)
                        elif distance <= outer_radius ** 2:
                            sample = (224, 229, 234, 255)
                        elif shadow_distance <= shadow_radius ** 2:
                            sample = (0, 0, 0, 64)
                        else:
                            sample = (0, 0, 0, 0)
                        sr, sg, sb, sa = sample
                        red += sr * sa
                        green += sg * sa
                        blue += sb * sa
                        alpha += sa
                samples = scale * scale
                out_alpha = (alpha + samples // 2) // samples
                if alpha:
                    row.extend(((red + alpha // 2) // alpha,
                                (green + alpha // 2) // alpha,
                                (blue + alpha // 2) // alpha,
                                out_alpha))
                else:
                    row.extend((0, 0, 0, 0))
            raw.extend(row)

        def chunk(kind: bytes, data: bytes) -> bytes:
            return (struct.pack(">I", len(data)) + kind + data
                    + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF))

        header = struct.pack(">2I5B", size, size, 8, 6, 0, 0, 0)
        png_data = (b"\x89PNG\r\n\x1a\n"
                    + chunk(b"IHDR", header)
                    + chunk(b"IDAT", zlib.compress(bytes(raw), 6))
                    + chunk(b"IEND", b""))
        return base64.b64encode(png_data).decode("ascii")

    def _on_enter(self, _event) -> None:
        self._hovered = self._enabled
        self._draw()

    def _on_leave(self, _event) -> None:
        self._hovered = False
        self._draw()

    def _on_press(self, _event) -> str:
        if self._enabled:
            self._pressed = True
            self.focus_set()
            self._draw()
        return "break"

    def _on_release(self, event) -> str:
        activate = self._enabled and self._pressed and 0 <= event.x <= self.winfo_width() and 0 <= event.y <= self._height
        self._pressed = False
        self._draw()
        if activate:
            self._command()
        return "break"

    def _on_key_activate(self, _event) -> str:
        if self._enabled:
            self._command()
        return "break"


def find_program(names: tuple[str, ...], bundled_name: str) -> str:
    preferred_name = Path(bundled_name).name
    if sys.platform != "win32" and preferred_name.lower().endswith(".exe"):
        preferred_name = preferred_name[:-4]
    roots = [APP_DIR, Path(getattr(sys, "_MEIPASS", APP_DIR))]
    if getattr(sys, "frozen", False):
        roots.append(Path(sys.executable).resolve().parent)
    for root in tuple(roots):
        roots.extend((root / "_internal", root.parent / "Resources", root.parent / "Resources" / "_internal"))
    candidates = [root / "tools" / preferred_name for root in dict.fromkeys(roots)]
    if preferred_name != bundled_name:
        candidates.extend(root / "tools" / bundled_name for root in dict.fromkeys(roots))
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)

    # Source launches (including start_assistant.vbs) do not have PyInstaller's
    # temporary _internal directory as APP_DIR. Reuse tools extracted by the
    # installed one-file app so local processing and Resolve share one runtime.
    runtime_root = APP_DATA_DIR / "Runtime"
    try:
        runtime_dirs = sorted(
            (path for path in runtime_root.iterdir() if path.is_dir()),
            key=lambda path: path.stat().st_mtime,
            reverse=True,
        )
    except OSError:
        runtime_dirs = []
    for runtime_dir in runtime_dirs:
        for relative in (Path("_internal") / "tools" / preferred_name, Path("tools") / preferred_name):
            candidate = runtime_dir / relative
            if candidate.is_file():
                return str(candidate)

    for name in names:
        found = shutil.which(name)
        if found:
            return found
        if sys.platform == "darwin" and "/" not in name:
            for homebrew_path in (Path("/opt/homebrew/bin") / name, Path("/usr/local/bin") / name,
                                  Path("/opt/local/bin") / name):
                if homebrew_path.is_file():
                    return str(homebrew_path)
    return ""


def configured_program(settings: dict, key: str, names: tuple[str, ...], bundled_name: str) -> str:
    configured = str(settings.get(key, "")).strip()
    if configured and Path(configured).is_file():
        return configured
    detected = find_program(names, bundled_name)
    # Replace stale saved paths so the UI and subsequent runs use the recovered
    # executable instead of repeatedly reporting a moved Runtime directory.
    settings[key] = detected
    return detected


def default_settings() -> dict:
    return {
        "ffmpeg": find_program(("ffmpeg",), "ffmpeg.exe"),
        "deep_filter": find_program(("deep-filter", "deep_filter"), "deep-filter.exe"),
        "engine": "DeepFilterNet 人声降噪",
        "strength": 75,
    }


def load_settings() -> dict:
    settings = default_settings()
    saved = {}
    try:
        loaded = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        saved = loaded if isinstance(loaded, dict) else {}
        if isinstance(saved, dict):
            settings.update(saved)
    except (OSError, json.JSONDecodeError):
        pass
    settings["ffmpeg"] = configured_program(settings, "ffmpeg", ("ffmpeg",), "ffmpeg.exe")
    settings["deep_filter"] = configured_program(
        settings, "deep_filter", ("deep-filter", "deep_filter"), "deep-filter.exe"
    )
    if saved and any(saved.get(key) != settings[key] for key in ("ffmpeg", "deep_filter")):
        try:
            save_settings(settings)
        except OSError:
            pass
    settings.pop("output_dir", None)
    return settings


def save_settings(settings: dict) -> None:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    CONFIG_FILE.write_text(json.dumps(settings, ensure_ascii=False, indent=2), encoding="utf-8")


class ProcessError(RuntimeError):
    pass


def run_command(args: list[str], *, timeout: int | None = None) -> subprocess.CompletedProcess:
    try:
        result = subprocess.run(
            args,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except FileNotFoundError as exc:
        raise ProcessError(f"找不到程序：{args[0]}") from exc
    except subprocess.TimeoutExpired as exc:
        raise ProcessError(f"处理超时：{args[0]}") from exc
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "未知错误").strip()
        raise ProcessError(f"命令执行失败（{result.returncode}）：\n{detail[-2200:]}")
    return result


def ffmpeg_path(settings: dict) -> str:
    path = configured_program(settings, "ffmpeg", ("ffmpeg",), "ffmpeg.exe")
    if not path:
        program = "ffmpeg.exe" if sys.platform == "win32" else "ffmpeg"
        raise ProcessError(f"没有找到 {program}。请安装 FFmpeg 或在“引擎设置”中选择它。")
    return path


def ffprobe_path(settings: dict) -> str:
    probe_name = "ffprobe.exe" if sys.platform == "win32" else "ffprobe"
    bundled = find_program(("ffprobe.exe", "ffprobe"), probe_name)
    if bundled:
        return bundled
    sibling = Path(ffmpeg_path(settings)).with_name(probe_name)
    if sibling.is_file():
        return str(sibling)
    path = shutil.which(probe_name) or shutil.which("ffprobe.exe") or shutil.which("ffprobe")
    if not path or not Path(path).is_file():
        raise ProcessError(f"没有找到 {probe_name}，无法保留原视频的音画起始偏移。")
    return path


def _media_audio_video_timing(source: Path, settings: dict) -> tuple[float, float | None]:
    probe = run_command([
        ffprobe_path(settings), "-v", "error", "-show_streams", "-show_format",
        "-of", "json", str(source),
    ])
    metadata = json.loads(probe.stdout or "{}")
    format_start = 0.0
    try:
        format_start = float((metadata.get("format") or {}).get("start_time", 0.0))
    except (TypeError, ValueError):
        pass

    streams = metadata.get("streams") or []
    audio = next((stream for stream in streams if stream.get("codec_type") == "audio"), None)
    video = next((
        stream for stream in streams
        if stream.get("codec_type") == "video"
        and not (stream.get("disposition") or {}).get("attached_pic", 0)
    ), None)
    if audio is None:
        raise ProcessError("视频素材没有可处理的音轨。")
    try:
        audio_duration = float(audio.get("duration"))
        if audio_duration <= 0:
            audio_duration = None
    except (TypeError, ValueError):
        audio_duration = None
    if video is None:
        return 0.0, audio_duration

    def start_time(stream: dict) -> float:
        try:
            return float(stream.get("start_time"))
        except (TypeError, ValueError):
            return format_start

    return start_time(audio) - start_time(video), audio_duration


def deep_filter_path(settings: dict) -> str:
    path = configured_program(
        settings, "deep_filter", ("deep-filter", "deep_filter"), "deep-filter.exe"
    )
    if not path:
        program = "deep-filter.exe" if sys.platform == "win32" else "deep-filter"
        raise ProcessError(f"没有找到 DeepFilterNet 命令行程序。请在“引擎设置”中选择 {program}。")
    return path


def yt_dlp_path() -> str:
    bundled_name = "yt-dlp.exe" if sys.platform == "win32" else "yt-dlp_macos"
    found = find_program(("yt-dlp.exe", "yt-dlp", "yt-dlp_macos"), bundled_name)
    if found:
        return found
    program = "yt-dlp.exe" if sys.platform == "win32" else "yt-dlp"
    raise ProcessError(f"没有找到网页下载器 {program}。")


def deno_path() -> str:
    bundled_name = "deno.exe" if sys.platform == "win32" else "deno"
    return find_program(("deno.exe", "deno"), bundled_name)


def open_in_file_manager(path: Path) -> None:
    if sys.platform == "win32":
        os.startfile(str(path))
        return
    command = ["open", str(path)] if sys.platform == "darwin" else ["xdg-open", str(path)]
    subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, close_fds=True)


def unique_output_path(source: Path, output_dir: Path, suffix: str, extension: str | None = None) -> Path:
    output_dir.mkdir(parents=True, exist_ok=True)
    ext = extension or source.suffix
    candidate = output_dir / f"{source.stem}{suffix}{ext}"
    index = 2
    while candidate.exists():
        candidate = output_dir / f"{source.stem}{suffix}_{index}{ext}"
        index += 1
    return candidate


def _download_folder() -> Path:
    return Path.home() / "Downloads" / "降噪助手下载"


def _cache_folder() -> Path:
    return APP_CACHE_DIR


def cleanup_cache(max_age_days: int = 7) -> tuple[int, str | None]:
    """Remove files older than the retention period from the app-local cache."""
    cache_dir = _cache_folder()
    try:
        cache_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        return 0, f"无法创建缓存目录：{exc}"

    work_caches = [cache_dir / "DaVinciResolve"]
    runtime_root = APP_DATA_DIR / "Runtime"
    if runtime_root.is_dir():
        try:
            runtime_dirs = [path for path in runtime_root.iterdir() if path.is_dir() and not path.is_symlink()]
        except OSError:
            runtime_dirs = []
        for runtime_dir in runtime_dirs:
            work_caches.append(runtime_dir / "Cache" / "DaVinciResolve")
            work_caches.append(runtime_dir / "缓存" / "DaVinciResolve")
            try:
                for legacy_dir in runtime_dir.iterdir():
                    if (legacy_dir.is_dir() and not legacy_dir.is_symlink()
                            and "\ufffd" in legacy_dir.name):
                        work_caches.append(legacy_dir / "DaVinciResolve")
            except OSError:
                continue
    cutoff = time.time() - max_age_days * 24 * 60 * 60
    removed = 0
    seen: set[Path] = set()
    for work_cache in work_caches:
        try:
            if not work_cache.is_dir() or work_cache.is_symlink():
                continue
            resolved_root = work_cache.resolve()
            if resolved_root in seen:
                continue
            seen.add(resolved_root)
            for path in sorted(work_cache.rglob("*"), key=lambda item: len(item.parts), reverse=True):
                try:
                    if path.is_file() and not path.is_symlink() and path.stat().st_mtime < cutoff:
                        path.unlink()
                        removed += 1
                    elif path.is_dir() and not path.is_symlink() and not any(path.iterdir()):
                        path.rmdir()
                except OSError:
                    continue
        except OSError:
            continue
    return removed, None


def _url_is_direct_media(url: str) -> bool:
    parsed = urllib.parse.urlsplit(url)
    suffix = Path(urllib.parse.unquote(parsed.path)).suffix.lower()
    if suffix in MEDIA_EXTS:
        return True
    try:
        request = urllib.request.Request(
            url, method="HEAD", headers={"User-Agent": "Mozilla/5.0 DenoiseAssistant/1.0"}
        )
        with urllib.request.urlopen(request, timeout=15) as response:
            return response.headers.get_content_type().lower().startswith(("audio/", "video/"))
    except Exception:
        return False


def _download_direct_media(url: str, report: Callable[[int | None, str], None]) -> Path:
    folder = _download_folder()
    folder.mkdir(parents=True, exist_ok=True)
    request = urllib.request.Request(
        url, headers={"User-Agent": "Mozilla/5.0 DenoiseAssistant/1.0"}
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        headers = response.headers
        raw_name = headers.get_filename()
        if not raw_name:
            raw_name = urllib.parse.unquote(Path(urllib.parse.urlsplit(response.geturl()).path).name)
        raw_name = raw_name.replace("\\", "/").rsplit("/", 1)[-1]
        raw_name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", raw_name).strip(" .")[:160]
        content_type = headers.get_content_type().lower()
        suffix = Path(raw_name).suffix.lower()
        if suffix not in MEDIA_EXTS:
            guessed = mimetypes.guess_extension(content_type) or ""
            suffix = guessed.lower()
            raw_name = f"{Path(raw_name).stem or '下载素材'}{suffix}"
        if suffix not in MEDIA_EXTS:
            raise ProcessError(f"这个链接没有返回支持的音视频文件（{content_type}）。")
        source = unique_output_path(Path(raw_name), folder, "_下载")
        total = int(headers.get("Content-Length") or 0)
        received = 0
        last_report = 0.0
        try:
            with source.open("wb") as output:
                while chunk := response.read(1024 * 1024):
                    output.write(chunk)
                    received += len(chunk)
                    now = time.monotonic()
                    if now - last_report >= 0.4:
                        percent = round(received * 100 / total) if total > 0 else None
                        report(percent, "直链下载")
                        last_report = now
        except Exception:
            source.unlink(missing_ok=True)
            raise
    report(100, "下载完成")
    return source


def _download_platform_media(
    url: str, settings: dict, report: Callable[[int | None, str], None]
) -> Path:
    downloader = yt_dlp_path()
    ffmpeg = ffmpeg_path(settings)
    deno = deno_path()
    folder = _download_folder()
    folder.mkdir(parents=True, exist_ok=True)
    output_template = str(folder / "%(title).140B [%(id)s] %(epoch)s.%(ext)s")
    args = [
        downloader, "--no-playlist", "--no-colors", "--newline",
        "--format", "bestvideo*+bestaudio/best",
        "--merge-output-format", "mkv",
        "--ffmpeg-location", ffmpeg,
        "--output", output_template,
        "--print", "after_move:filepath",
        "--remote-components", "ejs:github",
    ]
    if deno:
        args.extend(("--js-runtimes", f"deno:{deno}"))
    args.append(url)

    download_started_at = time.time()
    try:
        process = subprocess.Popen(
            args, cwd=str(APP_DIR), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", errors="replace", bufsize=1,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except OSError as exc:
        raise ProcessError(f"无法启动网页下载器：{exc}") from exc

    output_lines: list[str] = []
    printed_paths: list[Path] = []
    if process.stdout is not None:
        for line in process.stdout:
            text_line = line.strip()
            if not text_line:
                continue
            output_lines.append(text_line)
            if len(output_lines) > 80:
                output_lines.pop(0)
            possible_path = Path(text_line.strip('"'))
            if possible_path.is_file():
                printed_paths.append(possible_path)
            match = re.search(r"(\d{1,3}(?:\.\d+)?)%", text_line)
            if match:
                report(max(0, min(100, round(float(match.group(1))))), "网页下载")
            elif any(stage in text_line.lower() for stage in ("merging", "extracting", "post-process")):
                report(None, "合并下载素材")
    result = process.wait()
    if result != 0:
        detail = "\n".join(output_lines[-12:]) or f"下载器退出代码 {result}"
        raise ProcessError(f"网页素材下载失败：\n{detail[-1800:]}")

    for candidate in reversed(printed_paths):
        if candidate.is_file() and candidate.suffix.lower() in MEDIA_EXTS:
            report(100, "下载完成")
            return candidate
    candidates = sorted(
        (path for path in folder.iterdir()
         if path.is_file() and path.suffix.lower() in MEDIA_EXTS
         and path.stat().st_mtime >= download_started_at - 1),
        key=lambda path: path.stat().st_mtime,
        reverse=True,
    )
    if candidates:
        report(100, "下载完成")
        return candidates[0]
    raise ProcessError("网页下载器结束了，但没有找到下载好的音视频文件。")


def download_media_link(
    url: str, settings: dict, report: Callable[[int | None, str], None]
) -> Path:
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
        raise ProcessError("请粘贴以 http:// 或 https:// 开头的音视频链接。")
    if _url_is_direct_media(url):
        try:
            return _download_direct_media(url, report)
        except (OSError, ValueError, urllib.error.URLError, ProcessError) as exc:
            report(None, "直链下载失败，尝试网页解析")
            try:
                return _download_platform_media(url, settings, report)
            except Exception as fallback_error:
                raise ProcessError(f"直链下载失败：{exc}\n网页解析也失败：{fallback_error}") from fallback_error
    return _download_platform_media(url, settings, report)


def _prepare_wav(
    source: Path, destination: Path, ffmpeg: str, target_duration: float | None = None
) -> None:
    # DeepFilterNet expects 48 kHz WAV. The app uses mono/stereo for voice work.
    audio_filter = "asetpts=PTS-STARTPTS,aresample=async=1:first_pts=0"
    if target_duration is not None and target_duration > 0:
        target_frames = round(target_duration * 48_000)
        audio_filter += f",apad=whole_len={target_frames},atrim=end_sample={target_frames}"
    run_command([
        ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-i", str(source),
        "-map", "0:a:0", "-vn", "-af", audio_filter,
        "-ac", "2", "-ar", "48000", "-c:a", "pcm_s16le", str(destination),
    ])


def _is_deepfilter_ready_wav(source: Path) -> bool:
    """Return whether a WAV already matches the model's input format."""
    try:
        with wave.open(str(source), "rb") as reader:
            return (
                reader.getcomptype() == "NONE"
                and reader.getframerate() == 48_000
                and reader.getnchannels() == 2
                and reader.getsampwidth() == 2
                and reader.getnframes() > 0
            )
    except (OSError, EOFError, wave.Error):
        return False


def _run_deepfilter(source_wav: Path, output_dir: Path, settings: dict, strength: int) -> Path:
    binary = deep_filter_path(settings)
    output_dir.mkdir(parents=True, exist_ok=True)
    attenuation_limit_db = max(0, min(100, int(strength)))
    run_command([
        binary, "-D", "-a", str(attenuation_limit_db),
        "-o", str(output_dir), str(source_wav),
    ])
    outputs = sorted(output_dir.glob("*.wav"), key=lambda p: p.stat().st_mtime, reverse=True)
    if not outputs:
        raise ProcessError("DeepFilterNet 已运行，但没有生成 WAV 文件。")
    return outputs[0]


def _run_deepfilter_with_startup_context(
    source_wav: Path, workdir: Path, settings: dict, ffmpeg: str, strength: int
) -> Path:
    # Warm up the recurrent model on one second of real opening audio, then
    # discard that context copy so the output remains aligned to the source.
    with wave.open(str(source_wav), "rb") as reader:
        sample_rate = reader.getframerate()
        total_frames = reader.getnframes()
    if sample_rate <= 0 or total_frames <= 0:
        raise ProcessError("转换后的音轨为空或格式无效。")
    strength = max(0, min(100, int(strength)))
    if strength == 0:
        return source_wav

    startup_context_seconds = 1.0
    preroll_frames = min(int(sample_rate * startup_context_seconds), total_frames)
    preroll_input = workdir / "source_with_startup_context.wav"
    preroll_filter = (
        f"[0:a]atrim=start_sample=0:end_sample={preroll_frames},"
        "asetpts=PTS-STARTPTS[context];"
        "[0:a]asetpts=PTS-STARTPTS[source];"
        "[context][source]concat=n=2:v=0:a=1[out]"
    )
    run_command([
        ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-i", str(source_wav),
        "-filter_complex", preroll_filter, "-map", "[out]", "-ar", str(sample_rate),
        "-ac", "2", "-c:a", "pcm_s16le", str(preroll_input),
    ])

    enhanced = _run_deepfilter(preroll_input, workdir / "deepfilter_out", settings, strength)
    aligned = workdir / "filtered_aligned.wav"
    expected_end = preroll_frames + total_frames
    run_command([
        ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-i", str(enhanced),
        "-af",
        f"apad=whole_len={expected_end},atrim=start_sample={preroll_frames}:"
        f"end_sample={expected_end},asetpts=PTS-STARTPTS",
        "-ar", str(sample_rate), "-ac", "2", "-c:a", "pcm_s16le", str(aligned),
    ])
    return aligned


def process_audio_file(source: Path, destination: Path, settings: dict) -> Path:
    ffmpeg = ffmpeg_path(settings)
    strength = int(settings.get("strength", 75))
    with tempfile.TemporaryDirectory(prefix="denoise-") as work:
        workdir = Path(work)
        prepared = workdir / "source_48k.wav"
        if _is_deepfilter_ready_wav(source):
            prepared = source
        else:
            _prepare_wav(source, prepared, ffmpeg)
        filtered = _run_deepfilter_with_startup_context(prepared, workdir, settings, ffmpeg, strength)
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(filtered, destination)
    return destination


def _extract_resolve_segments(
    source_wav: Path,
    segments: list[dict],
    export_start_frame: int,
    frame_rate: float,
    output_dir: Path,
) -> tuple[list[Path], list[dict]]:
    if frame_rate <= 0:
        raise ProcessError("Resolve 返回的时间线帧率无效。")
    output_dir.mkdir(parents=True, exist_ok=True)
    outputs: list[Path] = []
    active_segments: list[dict] = []
    try:
        with wave.open(str(source_wav), "rb") as reader:
            if reader.getcomptype() != "NONE":
                raise ProcessError("Resolve 导出的时间线 WAV 不是未压缩 PCM。")
            sample_rate = reader.getframerate()
            total_samples = reader.getnframes()
            channels = reader.getnchannels()
            sample_width = reader.getsampwidth()
            bytes_per_frame = channels * sample_width
            if sample_rate <= 0 or total_samples <= 0 or bytes_per_frame <= 0:
                raise ProcessError("Resolve 导出的时间线 WAV 为空或格式无效。")

            for index, segment in enumerate(segments, start=1):
                start_frame = int(segment.get("startFrame") or 0)
                duration_frames = int(segment.get("durationFrames") or 0)
                if duration_frames < 1:
                    raise ProcessError(f"第 {index} 段音频的时间线时长无效。")
                relative_start = max(0, start_frame - int(export_start_frame))
                relative_end = relative_start + duration_frames
                first_sample = round(relative_start * sample_rate / frame_rate)
                last_sample = round(relative_end * sample_rate / frame_rate)
                first_sample = max(0, min(total_samples, first_sample))
                last_sample = max(first_sample, min(total_samples, last_sample))
                if last_sample <= first_sample:
                    raise ProcessError(f"第 {index} 段音频超出 Resolve 导出范围。")

                reader.setpos(first_sample)
                audio = reader.readframes(last_sample - first_sample)
                if len(audio) < (last_sample - first_sample) * bytes_per_frame:
                    raise ProcessError(f"第 {index} 段 WAV 数据不完整。")
                if sample_width == 1:
                    is_silent = audio.count(b"\x80") == len(audio)
                else:
                    is_silent = audio.count(b"\x00") == len(audio)
                if is_silent:
                    continue
                destination = output_dir / f"source_{index:03d}.wav"
                with wave.open(str(destination), "wb") as writer:
                    writer.setnchannels(channels)
                    writer.setsampwidth(sample_width)
                    writer.setframerate(sample_rate)
                    writer.writeframes(audio)
                outputs.append(destination)
                active_segments.append(segment)
    except (OSError, EOFError, wave.Error) as exc:
        raise ProcessError(f"无法从 Resolve WAV 中提取启用的片段：{exc}") from exc
    return outputs, active_segments


def process_audio_files(sources: list[Path], destinations: list[Path], settings: dict) -> list[Path]:
    """Denoise independent clips in one DeepFilterNet process."""
    if not sources or len(sources) != len(destinations):
        raise ProcessError("批量降噪的音频片段列表无效。")
    ffmpeg = ffmpeg_path(settings)
    strength = max(0, min(100, int(settings.get("strength", 75))))
    with tempfile.TemporaryDirectory(prefix="denoise-batch-") as work:
        workdir = Path(work)
        prepared_sources: list[Path] = []
        for index, source in enumerate(sources, start=1):
            if not source.is_file():
                raise ProcessError(f"找不到第 {index} 段导出 WAV。")
            if _is_deepfilter_ready_wav(source):
                prepared_sources.append(source)
            else:
                prepared = workdir / f"prepared_{index:03d}.wav"
                _prepare_wav(source, prepared, ffmpeg)
                prepared_sources.append(prepared)

        if strength == 0:
            for source, destination in zip(prepared_sources, destinations):
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, destination)
            return destinations

        prerolls: list[Path] = []
        alignment: list[tuple[int, int]] = []
        for index, source in enumerate(prepared_sources, start=1):
            with wave.open(str(source), "rb") as reader:
                sample_rate = reader.getframerate()
                total_frames = reader.getnframes()
            if sample_rate <= 0 or total_frames <= 0:
                raise ProcessError(f"第 {index} 段音频为空或格式无效。")

            preroll_frames = min(sample_rate, total_frames)
            preroll_input = workdir / f"segment_{index:03d}_with_startup_context.wav"
            preroll_filter = (
                f"[0:a]atrim=start_sample=0:end_sample={preroll_frames},"
                "asetpts=PTS-STARTPTS[context];"
                "[0:a]asetpts=PTS-STARTPTS[source];"
                "[context][source]concat=n=2:v=0:a=1[out]"
            )
            run_command([
                ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-i", str(source),
                "-filter_complex", preroll_filter, "-map", "[out]", "-ar", str(sample_rate),
                "-ac", "2", "-c:a", "pcm_s16le", str(preroll_input),
            ])
            prerolls.append(preroll_input)
            alignment.append((preroll_frames, total_frames))

        binary = deep_filter_path(settings)
        attenuation_limit_db = max(0, min(100, int(strength)))
        for batch_start in range(0, len(prerolls), 100):
            batch = prerolls[batch_start:batch_start + 100]
            output_dir = workdir / f"deepfilter_batch_{batch_start // 100 + 1:03d}"
            output_dir.mkdir(parents=True, exist_ok=True)
            run_command([
                binary, "-D", "-a", str(attenuation_limit_db), "-o", str(output_dir),
                *(str(path) for path in batch),
            ])
            outputs = list(output_dir.glob("*.wav"))
            if len(outputs) != len(batch):
                raise ProcessError(
                    f"DeepFilterNet 处理了 {len(outputs)}/{len(batch)} 段音频。"
                )

            remaining = set(outputs)
            by_mtime = sorted(outputs, key=lambda path: (path.stat().st_mtime_ns, path.name))
            for local_index, preroll_input in enumerate(batch):
                global_index = batch_start + local_index
                matching = [
                    path for path in remaining
                    if preroll_input.stem.casefold() in path.stem.casefold()
                ]
                enhanced = matching[0] if matching else next(
                    (path for path in by_mtime if path in remaining), None
                )
                if enhanced is None:
                    raise ProcessError(f"找不到第 {global_index + 1} 段降噪结果。")
                remaining.remove(enhanced)

                preroll_frames, total_frames = alignment[global_index]
                with wave.open(str(prepared_sources[global_index]), "rb") as reader:
                    sample_rate = reader.getframerate()
                aligned = workdir / f"filtered_aligned_{global_index + 1:03d}.wav"
                expected_end = preroll_frames + total_frames
                run_command([
                    ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-i", str(enhanced),
                    "-af",
                    f"apad=whole_len={expected_end},atrim=start_sample={preroll_frames}:"
                    f"end_sample={expected_end},asetpts=PTS-STARTPTS",
                    "-ar", str(sample_rate), "-ac", "2", "-c:a", "pcm_s16le", str(aligned),
                ])
                destination = destinations[global_index]
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(aligned, destination)
    return destinations


def process_video_file(source: Path, destination: Path, settings: dict) -> Path:
    ffmpeg = ffmpeg_path(settings)
    audio_offset, source_audio_duration = _media_audio_video_timing(source, settings)
    strength = int(settings.get("strength", 75))
    with tempfile.TemporaryDirectory(prefix="denoise-video-") as work:
        workdir = Path(work)
        prepared = workdir / "source_48k.wav"
        _prepare_wav(source, prepared, ffmpeg, source_audio_duration)
        filtered = _run_deepfilter_with_startup_context(prepared, workdir, settings, ffmpeg, strength)

        destination.parent.mkdir(parents=True, exist_ok=True)
        audio_codec = "libopus" if destination.suffix.lower() == ".webm" else "aac"
        mux = [
            ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-copyts", "-start_at_zero",
            "-i", str(source), "-itsoffset", f"{audio_offset:.9f}", "-i", str(filtered),
            "-map", "0:v?", "-map", "1:a:0", "-map_metadata", "0", "-map_chapters", "0",
            "-c:v", "copy", "-c:a", audio_codec, "-b:a", "192k", str(destination),
        ]
        try:
            run_command(mux)
        except ProcessError:
            # Some codecs cannot be muxed into the source container. MKV can keep
            # the original video stream without re-encoding it.
            try:
                destination.unlink(missing_ok=True)
            except OSError:
                pass
            fallback = unique_output_path(source, destination.parent, "_降噪", ".mkv")
            fallback_mux = mux[:-1] + [str(fallback)]
            run_command(fallback_mux)
            destination = fallback
    return destination


def process_media(source: Path, settings: dict) -> Path:
    source = source.expanduser().resolve()
    if not source.is_file():
        raise ProcessError(f"找不到素材：{source}")
    if source.suffix.lower() not in MEDIA_EXTS:
        raise ProcessError(f"暂不支持这种文件格式：{source.suffix or '无扩展名'}")
    out_dir = source.parent
    if source.suffix.lower() in VIDEO_EXTS:
        destination = unique_output_path(source, out_dir, "_降噪")
        return process_video_file(source, destination, settings)
    destination = unique_output_path(source, out_dir, "_降噪", ".wav")
    return process_audio_file(source, destination, settings)


class DenoiseAssistant:
    BG = "#0c0c0c"
    PANEL = "#161616"
    PANEL_ALT = "#101010"
    BORDER = "#353535"
    TEXT = "#f4f4f4"
    MUTED = "#c5c5c5"
    ACCENT = "#eeeeee"
    BUTTON_BG = "#222222"
    BUTTON_PRIMARY = "#3c3c3c"
    GREEN = "#f4f4f4"
    RED = "#ff7979"

    def __init__(self, root: tk.Tk):
        self.root = root
        self.settings = load_settings()
        self.files: list[Path] = []
        self.output_queue: queue.Queue = queue.Queue()
        self.worker: threading.Thread | None = None
        self.is_processing = False
        self.resolve_bridge = ResolveBridge()
        self.resolve_bridge.touch_client()
        self.resolve_script_updated = False
        self.resolve_setup_error: str | None = None
        try:
            if not self.resolve_bridge.script_is_current():
                self.resolve_bridge.install_script()
                self.resolve_script_updated = True
        except (OSError, ResolveBridgeError) as exc:
            self.resolve_setup_error = str(exc)
        self.resolve_request_pending = False
        self.resolve_mode_active = False
        self.resolve_timeline_info: dict | None = None
        self.resolve_track_options: list[dict] = []
        self.resolve_was_connected = False
        self.cache_cleanup_count, self.cache_setup_error = cleanup_cache()
        self._configure_window()
        self.root.protocol("WM_DELETE_WINDOW", self.exit_assistant)
        self._build_ui()
        self._refresh_engine_status()
        self._fit_window_to_content()
        self.root.after(150, self._drain_queue)
        self.root.after(750, self._refresh_resolve_status)

    def _configure_window(self) -> None:
        self.root.title("降噪助手")
        self.root.geometry("405x720")
        self.root.minsize(220, 360)
        self.root.resizable(False, False)
        self.root.configure(bg=self.BG)
        self.root.attributes("-topmost", True)
        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure("TCombobox", fieldbackground=self.PANEL_ALT, background=self.PANEL_ALT,
                        foreground=self.TEXT, arrowcolor=self.TEXT,
                        bordercolor=self.BORDER, lightcolor=self.BORDER, darkcolor=self.BORDER,
                        padding=(8, 5), font=("Microsoft YaHei UI", 10))
        style.map("TCombobox", fieldbackground=[("readonly", self.PANEL_ALT), ("disabled", self.PANEL)],
                  foreground=[("readonly", self.TEXT), ("disabled", self.MUTED)],
                  selectbackground=[("readonly", self.PANEL_ALT)],
                  selectforeground=[("readonly", self.TEXT)])
        self.root.option_add("*TCombobox*Listbox.background", self.PANEL_ALT)
        self.root.option_add("*TCombobox*Listbox.foreground", self.TEXT)
        self.root.option_add("*TCombobox*Listbox.selectBackground", "#505050")
        self.root.option_add("*TCombobox*Listbox.selectForeground", "#ffffff")
        style.configure("Horizontal.TScale", background=self.PANEL, troughcolor="#454545")
        style.configure("Denoise.Horizontal.TProgressbar", troughcolor="#454545",
                        background="#eeeeee", bordercolor="#454545",
                        lightcolor="#eeeeee", darkcolor="#eeeeee", thickness=7)

    def _fit_window_to_content(self) -> None:
        self.root.update_idletasks()
        screen_w = self.root.winfo_screenwidth()
        screen_h = self.root.winfo_screenheight()
        available_h = max(360, screen_h - 48)
        available_w = max(220, screen_w - 24)
        width = min(450, available_w, int(available_h * 9 / 16))
        width = max(220, width)
        height = round(width * 16 / 9)
        x = max(0, (screen_w - width) // 2)
        y = max(0, (screen_h - height) // 2)
        self.root.geometry(f"{width}x{height}+{x}+{y}")
        self.root.update_idletasks()

        wrap_width = max(160, width - 44)
        self.resolve_timeline_label.configure(wraplength=max(100, width - 120))
        self.resolve_hint_label.configure(wraplength=wrap_width)
        self.cache_info_label.configure(wraplength=max(110, width - 115))
        self.engine_status.configure(wraplength=wrap_width)
        self.strength_help_label.configure(wraplength=wrap_width)
        self.local_help_label.configure(wraplength=wrap_width)

        try:
            base_scaling = float(self.root.tk.call("tk", "scaling"))
        except (tk.TclError, TypeError, ValueError):
            base_scaling = 1.0
        scale = 1.0
        for _ in range(6):
            try:
                self.root.tk.call("tk", "scaling", base_scaling * scale)
            except tk.TclError:
                break
            self.root.update_idletasks()
            content_height = self.body_content.winfo_reqheight()
            if content_height <= height:
                break
            next_scale = max(0.58, scale * height / content_height * 0.96)
            if next_scale >= scale:
                break
            scale = next_scale

        try:
            self.root.tk.call("tk", "scaling", base_scaling * scale)
        except tk.TclError:
            pass
        self.root.update_idletasks()

        self.root.geometry(f"{width}x{height}+{x}+{y}")
        self.root.minsize(width, height)
        self.root.maxsize(width, height)
        self.root.update_idletasks()
        self.scroll_canvas.yview_moveto(0.0)

    def _card(self, parent: tk.Widget, title: str | None = None) -> tk.Frame:
        frame = tk.Frame(parent, bg=self.PANEL, highlightbackground=self.BORDER, highlightthickness=1)
        if title:
            tk.Label(frame, text=title, bg=self.PANEL, fg=self.TEXT, font=("Microsoft YaHei UI", 10, "bold"))\
                .pack(anchor="w", padx=8, pady=(4, 2))
        return frame

    def _button(self, parent: tk.Widget, text: str, command: Callable, primary: bool = False,
                compact: bool = False) -> RoundedButton:
        return RoundedButton(parent, text, command, self.BUTTON_BG, self.BUTTON_PRIMARY, primary, compact)

    def _build_ui(self) -> None:
        viewport = tk.Frame(self.root, bg=self.BG)
        viewport.pack(fill="both", expand=True)
        self.scroll_canvas = tk.Canvas(viewport, bg=self.BG, highlightthickness=0, bd=0)
        self.scroll_canvas.pack(side="left", fill="both", expand=True)
        body = tk.Frame(self.scroll_canvas, bg=self.BG, padx=8, pady=3)
        self.body_content = body
        self.scroll_window = self.scroll_canvas.create_window((0, 0), window=body, anchor="nw")
        body.bind("<Configure>", lambda _event: self.scroll_canvas.configure(
            scrollregion=self.scroll_canvas.bbox("all")))
        self.scroll_canvas.bind("<Configure>", lambda event: self.scroll_canvas.itemconfigure(
            self.scroll_window, width=event.width))
        self.root.bind_all("<MouseWheel>", self._scroll_with_mousewheel)

        top = tk.Frame(body, bg=self.BG)
        top.pack(fill="x", pady=(0, 1))
        tk.Label(top, text="✂ 降噪助手", bg=self.BG, fg=self.TEXT,
                 font=("Microsoft YaHei UI", 13, "bold")).pack(side="left")
        self.resolve_button = self._button(top, "刷新时间线", self._open_resolve_mode, compact=True)
        self.resolve_button.pack(side="right", padx=(7, 0))
        self.resolve_status_label = tk.Label(top, text="未连接", bg=self.BG, fg=self.MUTED,
                                             font=("Microsoft YaHei UI", 8))
        self.resolve_status_label.pack(side="right")

        resolve_card = self._card(body, "DaVinci Resolve 时间线降噪")
        resolve_card.pack(fill="x", pady=(0, 3))
        current_line = tk.Frame(resolve_card, bg=self.PANEL)
        current_line.pack(fill="x", padx=8, pady=(1, 1))
        tk.Label(current_line, text="当前时间线", bg=self.PANEL, fg=self.MUTED,
                 font=("Microsoft YaHei UI", 9)).pack(side="left")
        self.resolve_timeline_label = tk.Label(current_line, text="等待 Resolve 连接",
                                               bg=self.PANEL, fg=self.TEXT, anchor="e",
                                               justify="right", wraplength=260,
                                               font=("Microsoft YaHei UI", 9, "bold"))
        self.resolve_timeline_label.pack(side="right", fill="x", expand=True, padx=(8, 0))

        track_line = tk.Frame(resolve_card, bg=self.PANEL)
        track_line.pack(fill="x", padx=8, pady=(1, 2))
        tk.Label(track_line, text="处理音轨", bg=self.PANEL, fg=self.MUTED,
                 font=("Microsoft YaHei UI", 9)).pack(side="left", padx=(0, 8))
        self.resolve_track_var = tk.StringVar(value="音频 1")
        self.resolve_track_combo = ttk.Combobox(
            track_line, textvariable=self.resolve_track_var, state="disabled", values=("音频 1",),
        )
        self.resolve_track_combo.pack(side="left", fill="x", expand=True)
        self.resolve_track_combo.current(0)
        self.resolve_track_combo.bind("<<ComboboxSelected>>", self._update_resolve_output_hint)

        strength_row = tk.Frame(resolve_card, bg=self.PANEL)
        strength_row.pack(fill="x", padx=8, pady=(3, 0))
        self.strength_var = tk.IntVar(value=max(0, min(100, int(self.settings.get("strength", 75)))))
        self.strength_label = tk.Label(strength_row, text="统一降噪强度", bg=self.PANEL, fg=self.TEXT,
                                       font=("Microsoft YaHei UI", 9, "bold"))
        self.strength_label.pack(side="left")
        strength_stepper = tk.Frame(strength_row, bg=self.PANEL_ALT,
                                    highlightbackground=self.BORDER, highlightthickness=1)
        strength_stepper.pack(side="right", pady=1)
        self._button(strength_stepper, "−", lambda: self._adjust_strength(-1), compact=True)\
            .pack(side="left", padx=(2, 1), pady=2)
        self.strength_value_label = tk.Label(strength_stepper, text="35 dB", width=6,
                                             bg=self.PANEL_ALT, fg=self.TEXT,
                                             font=("Microsoft YaHei UI", 9, "bold"))
        self.strength_value_label.pack(side="left")
        self._button(strength_stepper, "+", lambda: self._adjust_strength(1), compact=True)\
            .pack(side="left", padx=(1, 2), pady=2)
        strength_controls = tk.Frame(resolve_card, bg=self.PANEL)
        strength_controls.pack(fill="x", padx=8, pady=(0, 0))
        self.strength_canvas = tk.Canvas(strength_controls, height=32, bg=self.PANEL,
                                        highlightthickness=0, bd=0, cursor="hand2", takefocus=True)
        self.strength_canvas.pack(fill="x", expand=True)
        self.strength_canvas.bind("<Configure>", lambda _event: self._draw_strength_slider())
        self.strength_canvas.bind("<Button-1>", self._set_strength_from_event)
        self.strength_canvas.bind("<B1-Motion>", self._set_strength_from_event)
        self.strength_help_label = tk.Label(
            resolve_card,
            text="时间线与本地素材共用此强度；数值为最大衰减量（dB），越高降噪越强，可能削弱轻声。0 dB 不降噪。",
            bg=self.PANEL, fg=self.MUTED, wraplength=345, justify="left",
            font=("Microsoft YaHei UI", 8),
        )
        self.strength_help_label.pack(anchor="w", padx=8, pady=(0, 2))
        self._update_strength()

        if self.resolve_setup_error:
            resolve_hint = f"Resolve 连接设置失败：{self.resolve_setup_error}"
            resolve_hint_color = self.RED
        elif self.resolve_script_updated:
            resolve_hint = "已自动更新 Resolve 脚本。回到 Resolve 再运行“工作区 → 脚本 → Utility → 降噪助手-修复版”；菜单未刷新时重启 Resolve。"
            resolve_hint_color = "#e2b95b"
        else:
            watcher_state = self.resolve_bridge.get_watcher_status()
            resolve_hint = "在 Resolve 运行“工作区 → 脚本 → Utility → 降噪助手-修复版”，后台监听器会自动打开本软件并连接时间线。"
            if sys.platform == "darwin":
                resolve_hint = "在 Resolve 运行“工作区 → 脚本 → Utility → 降噪助手-修复版”；若助手未自动打开，请先手动启动本软件。"
            elif watcher_state == "disabled":
                resolve_hint = "Resolve 自动启动监听器已关闭。请先打开本软件，再运行 Resolve 菜单脚本。可用“降噪助手.exe --enable-watcher”重新启用。"
            elif watcher_state == "session_only":
                resolve_hint += "（本次登录内可用；请检查 Windows 启动项权限。）"
            elif watcher_state not in {"ready", "running"}:
                resolve_hint = "后台监听器未就绪。请重启降噪助手；若仍失败，请检查 Windows 启动项权限。"
            resolve_hint_color = self.MUTED
        self.resolve_hint_label = tk.Label(
            resolve_card, text=resolve_hint,
            bg=self.PANEL, fg=resolve_hint_color, wraplength=345, justify="left",
            font=("Microsoft YaHei UI", 8),
        )
        self.resolve_hint_label.pack(anchor="w", padx=8, pady=(0, 2))
        cache_row = tk.Frame(resolve_card, bg=self.PANEL)
        cache_row.pack(fill="x", padx=8, pady=(0, 2))
        cache_note = "临时缓存 7 天清理；成品保留"
        if self.cache_setup_error:
            cache_note = self.cache_setup_error
        self.cache_info_label = tk.Label(cache_row, text=cache_note, bg=self.PANEL, fg=self.RED if self.cache_setup_error else self.MUTED,
                                         wraplength=235, justify="left", font=("Microsoft YaHei UI", 8))
        self.cache_info_label.pack(side="left", fill="x", expand=True)
        self._button(cache_row, "打开缓存", self._open_cache_folder, compact=True).pack(side="right")

        resolve_options = tk.Frame(resolve_card, bg=self.PANEL)
        resolve_options.pack(fill="x", padx=6, pady=(0, 3))
        self.resolve_range_var = tk.BooleanVar(value=False)
        tk.Checkbutton(
            resolve_options, text="只处理时间线 In/Out 标记范围", variable=self.resolve_range_var,
            bg=self.PANEL, fg=self.TEXT, activebackground=self.PANEL, activeforeground=self.TEXT,
            selectcolor=self.PANEL_ALT, font=("Microsoft YaHei UI", 8), padx=0, pady=0,
        ).pack(anchor="w")
        self.resolve_process_button = self._button(
            resolve_card, "生成降噪并添加到 DaVinci", self._start_selected_resolve_processing, primary=True,
        )
        self.resolve_process_button.pack(fill="x", padx=8, pady=(1, 3))
        self.resolve_process_button.configure(state="disabled")

        engine_card = self._card(body, "专业降噪 · 全部离线")
        engine_card.pack(fill="x", pady=(0, 3))
        engine_row = tk.Frame(engine_card, bg=self.PANEL)
        engine_row.pack(fill="x", padx=8)
        tk.Label(engine_row, text="降噪模块", bg=self.PANEL, fg=self.MUTED,
                 font=("Microsoft YaHei UI", 9)).pack(anchor="w", pady=(0, 2))
        self.engine_var = tk.StringVar(value="现有降噪 · DeepFilterNet")
        self.engine_combo = ttk.Combobox(engine_row, textvariable=self.engine_var, state="readonly",
                                         values=("现有降噪 · DeepFilterNet",))
        self.engine_combo.pack(fill="x", ipady=1)
        self.engine_combo.bind("<<ComboboxSelected>>", lambda _event: self._refresh_engine_status())
        self.engine_status = tk.Label(engine_card, text="", bg=self.PANEL, fg=self.MUTED, justify="left",
                                      wraplength=345, font=("Microsoft YaHei UI", 9))
        self.engine_status.pack(anchor="w", padx=8, pady=(2, 2))

        self.auto_close_var = tk.BooleanVar(value=True)
        tk.Checkbutton(engine_card, text="处理完成后收起助手", variable=self.auto_close_var,
                       bg=self.PANEL, fg=self.TEXT, activebackground=self.PANEL, activeforeground=self.TEXT,
                       selectcolor=self.PANEL_ALT, font=("Microsoft YaHei UI", 8),
                       padx=0, pady=0).pack(anchor="w", padx=6, pady=(0, 2))

        media_card = self._card(body, "本地音频降噪")
        self.local_card = media_card
        media_card.pack(fill="x", expand=False)
        self.local_help_label = tk.Label(
            media_card, text="拖入或添加音视频；视频画面保留，仅替换音轨。",
            bg=self.PANEL, fg=self.MUTED, justify="left", wraplength=345,
            font=("Microsoft YaHei UI", 8),
        )
        self.local_help_label.pack(anchor="w", padx=8, pady=(0, 2))

        link_row = tk.Frame(media_card, bg=self.PANEL)
        link_row.pack(fill="x", padx=8, pady=(0, 2))
        tk.Label(link_row, text="链接", bg=self.PANEL, fg=self.MUTED,
                 font=("Microsoft YaHei UI", 9)).pack(side="left", padx=(0, 6))
        self.link_entry = tk.Entry(link_row, bg=self.PANEL_ALT, fg=self.TEXT,
                                   insertbackground=self.TEXT, relief="flat",
                                   font=("Microsoft YaHei UI", 9))
        self.link_entry.pack(side="left", fill="x", expand=True, ipady=4)
        self.link_entry.bind("<Return>", lambda _event: self.start_link_processing())
        self.link_button = self._button(link_row, "下载并降噪", self.start_link_processing, primary=True)
        self.link_button.pack(side="right", padx=(6, 0))

        list_holder = tk.Frame(media_card, bg=self.PANEL_ALT, highlightbackground=self.BORDER, highlightthickness=1)
        list_holder.pack(fill="x", padx=8)
        self.file_list = tk.Listbox(list_holder, bg=self.PANEL_ALT, fg=self.TEXT, selectbackground="#505050",
                                    selectforeground="white", highlightthickness=0, relief="flat",
                                    font=("Microsoft YaHei UI", 9), activestyle="none", height=2)
        self.file_list.pack(fill="x", padx=4, pady=2)
        self.file_list.insert("end", "还没有添加素材")
        self._enable_media_drop(list_holder)

        file_buttons = tk.Frame(media_card, bg=self.PANEL)
        file_buttons.pack(fill="x", padx=8, pady=1)
        self._button(file_buttons, "＋ 添加素材", self.add_files).pack(side="left", fill="x", expand=True)
        self._button(file_buttons, "移除选中", self.remove_selected).pack(side="left", fill="x", expand=True, padx=(6, 0))
        out_row = tk.Frame(media_card, bg=self.PANEL)
        out_row.pack(fill="x", padx=8, pady=(0, 2))
        tk.Label(out_row, text="输出位置", bg=self.PANEL, fg=self.MUTED,
                 font=("Microsoft YaHei UI", 9)).pack(side="left")
        tk.Label(out_row, text="素材所在文件夹", bg=self.PANEL_ALT, fg=self.TEXT,
                 anchor="w", font=("Microsoft YaHei UI", 9)).pack(side="left", fill="x", expand=True, padx=(8, 0), ipady=2)
        self.process_button = self._button(media_card, "生成本地降噪素材", self.start_processing, primary=True)
        self.process_button.pack(fill="x", padx=8, pady=(0, 1))
        local_progress_row = tk.Frame(media_card, bg=self.PANEL)
        local_progress_row.pack(fill="x", padx=8, pady=(0, 2))
        self.local_progress_label = tk.Label(local_progress_row, text="等待素材", width=11,
                                             anchor="w", bg=self.PANEL, fg=self.MUTED,
                                             font=("Microsoft YaHei UI", 8))
        self.local_progress_label.pack(side="left")
        self.local_progressbar = ttk.Progressbar(local_progress_row, mode="determinate",
                                                 maximum=1, value=0,
                                                 style="Denoise.Horizontal.TProgressbar")
        self.local_progressbar.pack(side="left", fill="x", expand=True)

        self.status_var = tk.StringVar(value="准备就绪。")

    def _refresh_resolve_status(self) -> None:
        self.resolve_bridge.touch_client()
        connected = self.resolve_bridge.is_connected()
        if connected:
            if not self.resolve_was_connected:
                self.resolve_status_label.configure(text="已连接", fg="#63d38a")
                self.resolve_was_connected = True
                self._request_resolve_timeline()
        else:
            was_connected = self.resolve_was_connected or self.resolve_timeline_info is not None
            self.resolve_was_connected = False
            self.resolve_status_label.configure(text="未连接", fg=self.MUTED)
            if not self.is_processing:
                self.resolve_timeline_info = None
                self.resolve_track_options = []
                self.resolve_track_combo.configure(state="disabled", values=("音频 1",))
                self.resolve_track_combo.current(0)
                self.resolve_track_var.set("音频 1")
                self.resolve_timeline_label.configure(text="等待 Resolve 连接")
                self.resolve_process_button.configure(state="disabled")
                if was_connected:
                    self.resolve_hint_label.configure(
                        text="连接已中断：请确认 Resolve 仍在运行，然后重新打开“工作区 → 脚本 → Utility → 降噪助手-修复版”。"
                    )
                else:
                    details = self.resolve_bridge.get_script_status().split("|", 1)
                    if len(details) == 2:
                        state, raw_stamp = details
                        try:
                            fresh = 0 <= time.time() - float(raw_stamp) <= 12
                        except ValueError:
                            fresh = False
                        if fresh:
                            explanations = {
                                "starting": "Resolve 脚本已启动，正在建立桥接。",
                                "owner_write_failed": "Resolve 脚本无法写入桥接邮箱。请重启降噪助手后再运行脚本。",
                                "heartbeat_write_failed": "Resolve 脚本无法写入心跳文件。请检查本机应用数据目录权限。",
                                "resolve_api_failed": "Resolve 脚本已运行，但无法初始化 Resolve API。请在 Resolve 控制台查看脚本错误。",
                                "stopped": "Resolve 桥接脚本已停止，请重新运行菜单脚本。",
                                "running": "Resolve 脚本正在运行，但桌面助手没有收到心跳。请重新运行脚本；若仍失败，请打开 Resolve 控制台查看脚本错误。",
                            }
                            detail = explanations.get(state)
                            if detail:
                                self.resolve_status_label.configure(text="脚本未连接", fg=self.RED)
                                self.resolve_hint_label.configure(text=detail)
        self.root.after(750, self._refresh_resolve_status)

    def _scroll_with_mousewheel(self, event: tk.Event) -> str | None:
        widget = self.root.winfo_containing(event.x_root, event.y_root)
        while widget is not None and widget is not self.scroll_canvas:
            widget = getattr(widget, "master", None)
        if widget is self.scroll_canvas:
            self.scroll_canvas.yview_scroll(-1 * int(event.delta / 120), "units")
            return "break"
        return None

    def _update_resolve_output_hint(self, *_args) -> None:
        selected = self.resolve_track_combo.current()
        if not 0 <= selected < len(self.resolve_track_options):
            return
        source_index = int(self.resolve_track_options[selected].get("index") or 1)
        output_index = source_index + 1
        self.resolve_hint_label.configure(
            text=f"降噪结果会放在 A{output_index}（紧跟所选 A{source_index} 音轨）。原音轨保持不变，可在 Resolve 中自行删留。"
        )

    def _open_cache_folder(self) -> None:
        try:
            retained = _cache_folder() / "已添加到时间线"
            retained.mkdir(parents=True, exist_ok=True)
            open_in_file_manager(_cache_folder())
        except OSError as exc:
            self.resolve_hint_label.configure(text=f"无法打开缓存目录：{exc}")

    def _open_resolve_mode(self) -> None:
        if self.is_processing or self.resolve_request_pending:
            return
        self.root.attributes("-topmost", False)
        self.resolve_mode_active = True
        try:
            if not self.resolve_bridge.script_is_current():
                script_path = self.resolve_bridge.install_script()
                self.resolve_status_label.configure(text="脚本已更新", fg="#e2b95b")
                messagebox.showinfo(
                    "DaVinci 脚本已安装或更新",
                    "脚本已安装到 DaVinci Resolve。\n\n"
                    "请重启 Resolve，再从“工作区 → 脚本 → Utility → 降噪助手-修复版”打开它。\n"
                    "脚本启动后，本软件会自动读取当前时间线和音轨。\n\n"
                    f"脚本位置：{script_path}",
                    parent=self.root,
                )
                return
            if not self.resolve_bridge.is_connected():
                self.resolve_status_label.configure(text="请启动脚本", fg="#e2b95b")
                self.resolve_hint_label.configure(
                    text="未收到 Resolve 脚本心跳。请确认 Resolve 已打开项目，再运行“工作区 → 脚本 → Utility → 降噪助手-修复版”；保持本软件运行。"
                )
                return
        except (OSError, ResolveBridgeError) as exc:
            self.resolve_status_label.configure(text="连接失败", fg=self.RED)
            self.resolve_hint_label.configure(text=f"连接失败：{exc}")
            messagebox.showerror("Resolve 脚本安装失败", str(exc), parent=self.root)
            return

        self._request_resolve_timeline()

    def _request_resolve_timeline(self) -> None:
        if self.resolve_request_pending or self.is_processing:
            return
        self.resolve_request_pending = True
        self.resolve_button.configure(state="disabled")
        self.resolve_track_combo.configure(state="disabled")
        self.resolve_process_button.configure(state="disabled")
        self.resolve_status_label.configure(text="正在读取…", fg=self.TEXT)
        self.worker = threading.Thread(target=self._fetch_resolve_timeline, daemon=True)
        self.worker.start()

    def _fetch_resolve_timeline(self) -> None:
        try:
            info = self.resolve_bridge.request("GetTimelineInfo", timeout=20)
            self.output_queue.put(("resolve_info", info))
        except Exception as exc:
            self.output_queue.put(("resolve_fetch_failed", str(exc)))

    def _update_resolve_timeline(self, info: dict) -> None:
        self.resolve_timeline_info = info
        tracks = info.get("audioTracks")
        if not isinstance(tracks, list):
            tracks = []
        project_name = str(info.get("projectName") or "DaVinci Resolve")
        timeline_name = str(info.get("timelineName") or "当前时间线")
        self.resolve_timeline_label.configure(text=timeline_name)
        if not tracks:
            self.resolve_track_options = []
            self.resolve_track_combo.configure(state="disabled", values=())
            self.resolve_track_var.set("")
            self.resolve_process_button.configure(state="disabled")
            self.resolve_hint_label.configure(text=f"{project_name} / {timeline_name}：当前时间线没有音频轨道。")
            return

        previous_index = self.resolve_track_combo.current()
        previous_track = self.resolve_track_options[previous_index] if 0 <= previous_index < len(self.resolve_track_options) else None
        self.resolve_track_options = tracks
        labels = []
        for track in tracks:
            index = int(track.get("index") or 0)
            name = str(track.get("name") or f"音频 {index}")
            suffix = "（已禁用）" if not track.get("enabled", True) else ""
            labels.append(f"{name}{suffix}")
        self.resolve_track_combo.configure(state="readonly", values=labels)
        preferred = next((i for i, track in enumerate(tracks)
                          if previous_track and int(track.get("index") or 0) == int(previous_track.get("index") or 0)), None)
        if preferred is None:
            preferred = next((i for i, track in enumerate(tracks)
                              if int(track.get("index") or 0) == 1), 0)
        preferred = int(preferred or 0)
        self.resolve_track_combo.current(preferred)
        self.resolve_process_button.configure(state="normal" if not self.is_processing else "disabled")
        self._update_resolve_output_hint()

    def _start_selected_resolve_processing(self) -> None:
        if not self.resolve_timeline_info or not self.resolve_track_options:
            self._open_resolve_mode()
            return
        selected = self.resolve_track_combo.current()
        if not 0 <= selected < len(self.resolve_track_options):
            messagebox.showinfo("选择处理音轨", "请先选择要处理的音轨。", parent=self.root)
            return
        self._start_resolve_processing(
            int(self.resolve_track_options[selected]["index"]),
            bool(self.resolve_range_var.get()),
            self.resolve_timeline_info,
        )

    def _start_resolve_processing(
        self, track_index: int, marked_range: bool, timeline_info: dict
    ) -> None:
        if self.is_processing:
            return
        self._save()
        settings = dict(self.settings)
        settings["strength"] = int(self.strength_var.get())
        try:
            ffmpeg_path(settings)
            deep_filter_path(settings)
        except ProcessError as exc:
            messagebox.showerror("引擎未就绪", str(exc), parent=self.root)
            return

        self.is_processing = True
        self.resolve_mode_active = True
        self.resolve_button.configure(state="disabled")
        self.resolve_track_combo.configure(state="disabled")
        self.resolve_process_button.configure(state="disabled")
        self.process_button.configure(state="disabled")
        self.link_button.configure(state="disabled")
        self._set_link_progress(None, "正在读取启用片段")
        self.status_var.set("正在导出时间线音频…")
        self.worker = threading.Thread(
            target=self._process_resolve_timeline,
            args=(track_index, marked_range, timeline_info, settings),
            daemon=True,
        )
        self.worker.start()

    def _process_resolve_timeline(
        self, track_index: int, marked_range: bool, timeline_info: dict, settings: dict,
    ) -> None:
        def report(percent: int | None, stage: str) -> None:
            self.output_queue.put(("resolve_progress", (percent, stage)))

        try:
            timeline_id = str(timeline_info.get("timelineId") or "")
            project_id = str(timeline_info.get("projectId") or "")
            timeline_name = str(timeline_info.get("timelineName") or "当前时间线")
            if not timeline_id or not project_id:
                raise ResolveBridgeError("没有取得 Resolve 项目和时间线标识，请点击“刷新时间线”后重试。")
            job_id = uuid.uuid4().hex[:12]
            job_folder = f"timeline_{time.strftime('%Y%m%d-%H%M%S')}_{job_id}"
            output_dir = _cache_folder() / "DaVinciResolve" / job_folder
            output_dir.mkdir(parents=True, exist_ok=True)
            export = self.resolve_bridge.request(
                "ExportAudio",
                {
                    "trackIndex": track_index,
                    "timelineId": timeline_id,
                    "projectId": project_id,
                    "exportRange": "inout" if marked_range else "timeline",
                    "outputDir": str(output_dir),
                    "customName": "timeline_audio",
                },
                timeout=6 * 60 * 60,
                progress=report,
            )
            exported_clips = export.get("clips")
            if not isinstance(exported_clips, list) or not exported_clips:
                raise ProcessError("所选范围内没有启用的音频片段可供降噪。")
            exported_audio = Path(str(export.get("filePath") or ""))
            if not exported_audio.is_file():
                raise ProcessError("Resolve 导出完成，但找不到时间线音频文件。")

            retained_dir = _cache_folder() / "Retained" / job_folder
            retained_dir.mkdir(parents=True, exist_ok=True)
            self.output_queue.put((
                "resolve_progress",
                (None, f"正在提取并批量降噪 {len(exported_clips)} 段有效音频"),
            ))
            with tempfile.TemporaryDirectory(prefix="resolve-audio-segments-") as segment_work:
                source_clips, active_clips = _extract_resolve_segments(
                    exported_audio,
                    exported_clips,
                    int(export.get("markIn") or 0),
                    float(export.get("frameRate") or 24.0),
                    Path(segment_work),
                )
                if not source_clips:
                    raise ProcessError("所选范围内的片段都是静音或空白，已跳过降噪。")
                self.output_queue.put((
                    "resolve_progress",
                    (None, f"检测到 {len(active_clips)} 段有声音，正在批量降噪"),
                ))
                denoised_paths = [
                    retained_dir / f"denoised_{index:03d}.wav"
                    for index in range(1, len(source_clips) + 1)
                ]
                process_audio_files(source_clips, denoised_paths, settings)

            denoised_clips = []
            for index, (clip, denoised_audio) in enumerate(zip(active_clips, denoised_paths), start=1):
                duration_frames = int(clip.get("durationFrames") or 0)
                record_frame = int(clip.get("startFrame") or 0)
                if duration_frames < 1:
                    raise ProcessError(f"第 {index} 段音频的时间线时长无效。")
                with wave.open(str(denoised_audio), "rb") as reader:
                    channel_count = reader.getnchannels()
                denoised_clips.append({
                    "filePath": str(denoised_audio),
                    "recordFrame": record_frame,
                    "durationFrames": duration_frames,
                })

            try:
                exported_audio.unlink(missing_ok=True)
            except OSError:
                pass
            self.output_queue.put(("resolve_progress", (None, "正在将降噪片段放回原时间位置")))
            imported = self.resolve_bridge.request(
                "AddAudio",
                {
                    "clips": denoised_clips,
                    "timelineId": timeline_id,
                    "projectId": project_id,
                    "sourceTrackIndex": track_index,
                    "audioTrackType": "mono" if channel_count == 1 else "stereo",
                },
                timeout=120,
                progress=report,
            )
            self.output_queue.put(("resolve_done", {
                "timelineName": timeline_name,
                "sourceTrack": track_index,
                "outputTrack": imported.get("trackIndex"),
                "clipCount": imported.get("clipCount", len(denoised_clips)),
                "outputDir": str(output_dir),
                "retainedDir": str(retained_dir),
            }))
        except Exception as exc:
            self.output_queue.put(("resolve_failed", str(exc)))

    def exit_assistant(self) -> None:
        self.resolve_bridge.clear_client()
        self.root.destroy()

    def _set_strength_from_event(self, event: tk.Event) -> None:
        width = max(1, self.strength_canvas.winfo_width())
        left, right = 12, max(13, width - 12)
        fraction = max(0.0, min(1.0, (event.x - left) / (right - left)))
        self.strength_var.set(round(fraction * 100))
        self._update_strength()

    def _draw_strength_slider(self) -> None:
        canvas = getattr(self, "strength_canvas", None)
        if canvas is None or not canvas.winfo_exists():
            return
        width, height = canvas.winfo_width(), canvas.winfo_height()
        if width <= 1 or height <= 1:
            return
        canvas.delete("all")
        left, right = 12, width - 12
        center_y = height // 2
        ratio = max(0.0, min(1.0, float(self.strength_var.get()) / 100.0))
        thumb_x = left + ratio * max(1, right - left)
        canvas.create_line(left, center_y, right, center_y,
                           fill="#464646", width=6, capstyle="round")
        if thumb_x > left:
            canvas.create_line(left, center_y, thumb_x, center_y,
                               fill=self.ACCENT, width=6, capstyle="round")
        if not hasattr(self, "_strength_thumb_image"):
            self._strength_thumb_image = tk.PhotoImage(
                master=canvas, data=RoundedButton._strength_thumb_png(), format="png")
        canvas.create_image(thumb_x, center_y, image=self._strength_thumb_image)

    def _adjust_strength(self, amount: int) -> None:
        self.strength_var.set(max(0, min(100, int(self.strength_var.get()) + amount)))
        self._update_strength()

    def _set_job_progress(self, current: int, total: int, state: str = "running") -> None:
        bar, label = self.local_progressbar, self.local_progress_label
        if total <= 0:
            bar.configure(maximum=1, value=0)
            label.configure(text="读取中" if state == "reading" else "无项目")
            return
        current = max(0, min(current, total))
        percent = round(current * 100 / total)
        bar.configure(maximum=total, value=current)
        if state == "reading":
            label.configure(text="读取中")
        elif state == "error":
            label.configure(text=f"失败 · {current}/{total}")
        else:
            label.configure(text=f"{current}/{total} · {percent}%")

    def _update_strength(self, _value: str = "") -> None:
        value = int(float(self.strength_var.get()))
        self.strength_value_label.configure(text=f"{value} dB")
        self.settings["strength"] = value
        self._save()
        self._draw_strength_slider()

    def _refresh_engine_status(self) -> None:
        self.settings["engine"] = self.engine_var.get()
        executable_suffix = ".exe" if sys.platform == "win32" else ""
        ffmpeg_name = f"ffmpeg{executable_suffix}"
        deep_filter_name = f"deep-filter{executable_suffix}"
        ffmpeg = configured_program(self.settings, "ffmpeg", ("ffmpeg",), "ffmpeg.exe")
        if not ffmpeg:
            self.engine_status.configure(text=f"请配置 {ffmpeg_name} 后开始处理。", fg=self.RED)
        elif "DeepFilterNet" in self.engine_var.get():
            binary = configured_program(
                self.settings, "deep_filter", ("deep-filter", "deep_filter"), "deep-filter.exe"
            )
            if binary:
                self.engine_status.configure(text="人声优先，适合持续环境底噪。DeepFilterNet CPU 引擎已就绪。", fg=self.GREEN)
            else:
                self.engine_status.configure(text=f"人声优先，适合持续环境底噪。请在“引擎设置”中选择 {deep_filter_name}。", fg=self.MUTED)
        self._save()

    def _save(self) -> None:
        self.settings["engine"] = self.engine_var.get() if hasattr(self, "engine_var") else self.settings.get("engine")
        self.settings["strength"] = int(self.strength_var.get()) if hasattr(self, "strength_var") else self.settings.get("strength", 75)
        try:
            save_settings(self.settings)
        except OSError:
            pass

    def add_files(self) -> None:
        paths = filedialog.askopenfilenames(title="选择音频或视频素材",
                                            filetypes=[("支持的媒体", "*.mp4 *.mov *.m4v *.mkv *.avi *.webm *.mts *.m2ts *.ts *.mxf *.wav *.wave *.mp3 *.m4a *.aac *.flac *.ogg *.opus *.wma *.aiff *.aif"),
                                                       ("所有文件", "*.*")])
        self._add_media_paths(paths)

    def _enable_media_drop(self, list_holder: tk.Frame) -> None:
        """Accept Explorer file drops on both the list and its surrounding area."""
        self._media_list_holder = list_holder
        if DND_FILES is None or not hasattr(list_holder, "drop_target_register"):
            self._drop_target_ready = False
            return
        try:
            for widget in (list_holder, self.file_list):
                widget.drop_target_register(DND_FILES)
                widget.dnd_bind("<<DropEnter>>", lambda _event: self._set_drop_highlight(list_holder, True))
                widget.dnd_bind("<<DropLeave>>", lambda _event: self._set_drop_highlight(list_holder, False))
                widget.dnd_bind("<<Drop>>", self._on_media_drop)
            self._drop_target_ready = True
        except (AttributeError, tk.TclError):
            self._drop_target_ready = False

    def _set_drop_highlight(self, list_holder: tk.Frame, active: bool) -> str:
        list_holder.configure(highlightbackground=self.ACCENT if active else self.BORDER)
        return "copy"

    def _on_media_drop(self, event) -> str:
        try:
            paths = self.root.tk.splitlist(event.data)
        except (tk.TclError, TypeError):
            paths = (str(event.data),)
        self._add_media_paths(paths)
        self._set_drop_highlight(self._media_list_holder, False)
        return "copy"

    def _add_media_paths(self, paths) -> None:
        existing = {os.path.normcase(os.path.abspath(str(item))) for item in self.files}
        added = 0
        skipped = 0
        for raw_path in paths:
            item = Path(str(raw_path)).expanduser()
            if item.suffix.lower() not in MEDIA_EXTS or not item.is_file():
                skipped += 1
                continue
            key = os.path.normcase(os.path.abspath(str(item)))
            if key in existing:
                continue
            self.files.append(item)
            existing.add(key)
            added += 1
        self._redraw_files()
        if added:
            self.status_var.set(f"已添加 {added} 个素材。")
        elif skipped:
            self.status_var.set("未添加文件：请拖入支持的音频或视频素材。")

    def remove_selected(self) -> None:
        indices = list(self.file_list.curselection())
        for index in reversed(indices):
            if 0 <= index < len(self.files):
                self.files.pop(index)
        self._redraw_files()

    def _redraw_files(self) -> None:
        self.file_list.delete(0, "end")
        if not self.files:
            self.file_list.insert("end", "还没有添加素材")
            return
        for item in self.files:
            kind = "视频" if item.suffix.lower() in VIDEO_EXTS else "音频"
            self.file_list.insert("end", f"{kind}   {item.name}")

    def configure_engines(self) -> None:
        dialog = tk.Toplevel(self.root)
        dialog.title("降噪引擎设置")
        dialog.configure(bg=self.BG)
        dialog.resizable(False, False)
        dialog.transient(self.root)
        dialog.grab_set()
        panel = tk.Frame(dialog, bg=self.PANEL, highlightbackground=self.BORDER, highlightthickness=1)
        panel.pack(fill="both", expand=True, padx=12, pady=12)
        tk.Label(panel, text="本地程序路径", bg=self.PANEL, fg=self.TEXT,
                 font=("Microsoft YaHei UI", 10, "bold")).pack(anchor="w", padx=12, pady=(12, 8))
        self.ffmpeg_var = tk.StringVar(value=self.settings.get("ffmpeg", ""))
        self.deep_var = tk.StringVar(value=self.settings.get("deep_filter", ""))
        executable_suffix = ".exe" if sys.platform == "win32" else ""
        self._path_row(panel, f"ffmpeg{executable_suffix}", self.ffmpeg_var, self._browse_ffmpeg)
        self._path_row(panel, f"deep-filter{executable_suffix}", self.deep_var, self._browse_deepfilter)
        tk.Label(panel, text="降噪核心固定使用 DeepFilterNet；FFmpeg 仅负责读取/转换媒体。",
                 bg=self.PANEL, fg=self.MUTED, justify="left", font=("Microsoft YaHei UI", 8)).pack(anchor="w", padx=12, pady=(8, 10))
        download_row = tk.Frame(panel, bg=self.PANEL)
        download_row.pack(fill="x", padx=12, pady=(0, 10))
        self._button(download_row, "FFmpeg 下载页", lambda: webbrowser.open("https://ffmpeg.org/download.html"))\
            .pack(side="left", fill="x", expand=True)
        self._button(download_row, "DeepFilterNet 发布页", lambda: webbrowser.open("https://github.com/Rikorose/DeepFilterNet/releases"))\
            .pack(side="left", fill="x", expand=True, padx=(6, 0))
        self._button(panel, "保存设置", lambda: self._save_engine_settings(dialog), primary=True).pack(fill="x", padx=12, pady=(0, 12))
        dialog.update_idletasks()
        dialog.geometry(f"{dialog.winfo_reqwidth()}x{dialog.winfo_reqheight()}")

    def _path_row(self, parent: tk.Widget, label: str, var: tk.StringVar, command: Callable) -> None:
        row = tk.Frame(parent, bg=self.PANEL)
        row.pack(fill="x", padx=12, pady=4)
        tk.Label(row, text=label, width=15, anchor="w", bg=self.PANEL, fg=self.MUTED,
                 font=("Microsoft YaHei UI", 8)).pack(side="left")
        entry = tk.Entry(row, textvariable=var, bg=self.PANEL_ALT, fg=self.TEXT, insertbackground=self.TEXT,
                         relief="flat", font=("Microsoft YaHei UI", 8))
        entry.pack(side="left", fill="x", expand=True, padx=6, ipady=5)
        self._button(row, "浏览", command).pack(side="right")

    def _browse_ffmpeg(self) -> None:
        if sys.platform == "win32":
            filetypes = [("ffmpeg.exe", "ffmpeg.exe"), ("程序", "*.exe")]
            title = "选择 ffmpeg.exe"
        else:
            filetypes = [("ffmpeg", "ffmpeg"), ("所有文件", "*")]
            title = "选择 ffmpeg"
        path = filedialog.askopenfilename(title=title, filetypes=filetypes)
        if path:
            self.ffmpeg_var.set(path)

    def _browse_deepfilter(self) -> None:
        filetypes = (("Windows 程序", "*.exe"), ("所有文件", "*.*")) if sys.platform == "win32" else (("deep-filter", "deep-filter"), ("所有文件", "*"))
        path = filedialog.askopenfilename(title="选择 DeepFilterNet 命令行程序", filetypes=filetypes)
        if path:
            self.deep_var.set(path)

    def _save_engine_settings(self, dialog: tk.Toplevel) -> None:
        self.settings["ffmpeg"] = self.ffmpeg_var.get().strip()
        self.settings["deep_filter"] = self.deep_var.get().strip()
        self._save()
        self._refresh_engine_status()
        dialog.destroy()
        self.status_var.set("引擎路径已保存。")

    def start_processing(self) -> None:
        if self.is_processing:
            return
        if not self.files:
            messagebox.showinfo("添加素材", "请先添加要处理的音频或视频素材。", parent=self.root)
            return
        self._save()
        try:
            ffmpeg_path(self.settings)
            deep_filter_path(self.settings)
        except ProcessError as exc:
            messagebox.showerror("引擎未就绪", str(exc), parent=self.root)
            return
        files = list(self.files)
        self.is_processing = True
        self.process_button.configure(state="disabled")
        self._set_job_progress(0, len(files))
        self.status_var.set(f"正在处理 0/{len(files)}…")
        self.worker = threading.Thread(target=self._process_batch, args=(files,), daemon=True)
        self.worker.start()

    def start_link_processing(self) -> None:
        if self.is_processing:
            return
        url = self.link_entry.get().strip()
        if not url:
            messagebox.showinfo("添加链接", "请粘贴音视频文件直链或公开视频页面链接。", parent=self.root)
            self.link_entry.focus_set()
            return
        self._save()
        try:
            ffmpeg_path(self.settings)
            deep_filter_path(self.settings)
        except ProcessError as exc:
            messagebox.showerror("引擎未就绪", str(exc), parent=self.root)
            return
        self.is_processing = True
        self.process_button.configure(state="disabled")
        self.link_button.configure(state="disabled")
        self._set_link_progress(None, "准备下载")
        self.status_var.set("正在下载链接素材…")
        self.worker = threading.Thread(
            target=self._download_and_process_link,
            args=(url, dict(self.settings)),
            daemon=True,
        )
        self.worker.start()

    def _download_and_process_link(self, url: str, settings: dict) -> None:
        successes: list[Path] = []
        failures: list[tuple[Path, str]] = []

        def report(percent: int | None, stage: str) -> None:
            self.output_queue.put(("link_progress", (percent, stage)))

        try:
            source = download_media_link(url, settings, report)
            self.output_queue.put(("link_downloaded", source))
            report(None, "下载完成，正在降噪")
            successes.append(process_media(source, settings))
        except Exception as exc:
            failures.append((Path("链接素材"), str(exc)))
        self.output_queue.put(("done", (successes, failures)))

    def _process_batch(self, files: list[Path]) -> None:
        successes: list[Path] = []
        failures: list[tuple[Path, str]] = []
        for index, source in enumerate(files, start=1):
            self.output_queue.put(("status", f"正在处理 {index}/{len(files)}：{source.name}"))
            try:
                output = process_media(source, self.settings)
                successes.append(output)
            except Exception as exc:
                failures.append((source, str(exc)))
            self.output_queue.put(("job_progress", (index, len(files), "running")))
        self.output_queue.put(("done", (successes, failures)))

    def _drain_queue(self) -> None:
        try:
            while True:
                kind, value = self.output_queue.get_nowait()
                if kind == "resolve_info":
                    self.resolve_request_pending = False
                    self.resolve_button.configure(state="normal")
                    self.resolve_status_label.configure(text="已连接", fg="#63d38a")
                    self.status_var.set("已自动连接 DaVinci 当前时间线。")
                    self._update_resolve_timeline(value)
                elif kind == "resolve_fetch_failed":
                    self.resolve_request_pending = False
                    self.resolve_button.configure(state="normal")
                    self.status_var.set("读取 DaVinci 时间线失败。")
                    self.resolve_status_label.configure(text="读取失败", fg=self.RED)
                    self.resolve_timeline_label.configure(text="读取时间线失败")
                    self.resolve_hint_label.configure(text=f"Resolve 连接问题：{value}")
                    self.resolve_timeline_info = None
                    self.resolve_track_options = []
                    self.resolve_track_combo.configure(state="disabled", values=("音频 1",))
                    self.resolve_track_combo.current(0)
                    self.resolve_track_var.set("音频 1")
                    self.resolve_process_button.configure(state="disabled")
                elif kind == "resolve_progress":
                    percent, stage = value
                    self.status_var.set(stage)
                    self._set_link_progress(percent, stage)
                elif kind == "resolve_done":
                    self.is_processing = False
                    self.resolve_mode_active = False
                    self.resolve_button.configure(state="normal")
                    self.resolve_track_combo.configure(
                        state="readonly" if self.resolve_track_options else "disabled"
                    )
                    self.resolve_process_button.configure(
                        state="normal" if self.resolve_track_options else "disabled"
                    )
                    self.process_button.configure(state="normal")
                    self.link_button.configure(state="normal")
                    if self.local_progressbar.cget("mode") == "indeterminate":
                        self.local_progressbar.stop()
                        self.local_progressbar.configure(mode="determinate", maximum=100, value=0)
                    self.local_progressbar.configure(value=100)
                    self.local_progress_label.configure(text="已送回 Resolve")
                    self.status_var.set("DaVinci 时间线降噪完成。")
                    self.resolve_hint_label.configure(
                        text=f"已处理 {value.get('clipCount', 0)} 段并写回“{value.get('timelineName') or '当前时间线'}”的 A{value.get('outputTrack')}。原音轨保持不变，可在 Resolve 中自行删留。"
                    )
                    self.root.after(1000, self.exit_assistant)
                elif kind == "resolve_failed":
                    self.is_processing = False
                    self.resolve_mode_active = False
                    self.resolve_button.configure(state="normal")
                    self.resolve_track_combo.configure(
                        state="readonly" if self.resolve_track_options else "disabled"
                    )
                    self.resolve_process_button.configure(
                        state="normal" if self.resolve_track_options else "disabled"
                    )
                    self.process_button.configure(state="normal")
                    self.link_button.configure(state="normal")
                    if self.local_progressbar.cget("mode") == "indeterminate":
                        self.local_progressbar.stop()
                        self.local_progressbar.configure(mode="determinate", maximum=100, value=0)
                    self.local_progress_label.configure(text="Resolve 处理失败")
                    self.status_var.set("DaVinci 时间线降噪失败。")
                    self.resolve_status_label.configure(text="处理失败", fg=self.RED)
                    self.resolve_hint_label.configure(text=f"DaVinci 处理问题：{value}")
                    messagebox.showerror("DaVinci 时间线降噪失败", value, parent=self.root)
                elif kind == "status":
                    self.status_var.set(value)
                    visible_status = value.split("：", 1)[0]
                    self.local_progress_label.configure(text=visible_status)
                elif kind == "job_progress":
                    self._set_job_progress(*value)
                elif kind == "link_progress":
                    self._set_link_progress(*value)
                elif kind == "link_downloaded":
                    self._add_media_paths((str(value),))
                elif kind == "done":
                    successes, failures = value
                    self.is_processing = False
                    self.process_button.configure(state="normal")
                    self.link_button.configure(state="normal")
                    if self.local_progressbar.cget("mode") == "indeterminate":
                        self.local_progressbar.stop()
                        self.local_progressbar.configure(mode="determinate", maximum=100, value=0)
                    total = len(successes) + len(failures)
                    self._set_job_progress(total, total)
                    self.local_progress_label.configure(text=f"完成 {len(successes)}/{total}")
                    self.status_var.set(f"处理完成：{len(successes)} 个成功，{len(failures)} 个失败。")
                    if self.auto_close_var.get() and successes and not failures:
                        self.root.iconify()
                    elif failures:
                        messagebox.showwarning("处理完成，但有失败项",
                                               "\n".join(f"{p.name}: {e}" for p, e in failures[:4]), parent=self.root)
                    elif successes:
                        if messagebox.askyesno("处理完成", f"已生成 {len(successes)} 个降噪素材。\n要打开输出文件夹吗？", parent=self.root):
                            try:
                                open_in_file_manager(successes[0].parent)
                            except OSError:
                                pass
        except queue.Empty:
            pass
        self.root.after(150, self._drain_queue)

    def _set_link_progress(self, percent: int | None, stage: str) -> None:
        bar = self.local_progressbar
        if percent is None:
            if bar.cget("mode") != "indeterminate":
                bar.stop()
                bar.configure(mode="indeterminate", maximum=100, value=0)
                bar.start(12)
            self.local_progress_label.configure(text=stage)
            return
        if bar.cget("mode") == "indeterminate":
            bar.stop()
            bar.configure(mode="determinate", maximum=100, value=0)
        percent = max(0, min(100, int(percent)))
        bar.configure(maximum=100, value=percent)
        self.local_progress_label.configure(text=f"{stage} {percent}%")

def main() -> int:
    try:
        root = TkinterDnD.Tk() if TkinterDnD is not None else tk.Tk()
    except (RuntimeError, tk.TclError):
        # A broken native tkdnd binary must not prevent the app from opening.
        # The Add Files button remains available if drag-and-drop cannot load.
        root = tk.Tk()
    DenoiseAssistant(root)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
