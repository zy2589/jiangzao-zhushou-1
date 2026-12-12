from __future__ import annotations

import json
import os
import shlex
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Callable


class ResolveBridgeError(RuntimeError):
    pass


def _lua_quote(value: str) -> str:
    try:
        encoded = value.encode("mbcs")
    except (LookupError, UnicodeEncodeError):
        encoded = value.encode("utf-8")
    pieces = ['"']
    for byte in encoded:
        if byte == 34:
            pieces.append('\\"')
        elif byte == 92:
            pieces.append("\\\\")
        elif 32 <= byte <= 126:
            pieces.append(chr(byte))
        else:
            pieces.append(f"\\{byte:03d}")
    pieces.append('"')
    return "".join(pieces)


def _lua_value(value) -> str:
    if value is None:
        return "nil"
    if value is True:
        return "true"
    if value is False:
        return "false"
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, str):
        return _lua_quote(value)
    if isinstance(value, (list, tuple)):
        return "{" + ",".join(_lua_value(item) for item in value) + "}"
    if isinstance(value, dict):
        fields = []
        for key, item in value.items():
            if not isinstance(key, str) or not key.isidentifier():
                raise TypeError("Lua bridge table keys must be identifiers.")
            fields.append(f"{key}={_lua_value(item)}")
        return "{" + ",".join(fields) + "}"
    raise TypeError(f"Unsupported Lua bridge value: {type(value).__name__}")


def _restore_lua_bytes(value):
    if isinstance(value, str):
        encoded = bytearray()
        for char in value:
            codepoint = ord(char)
            if 0xE000 <= codepoint <= 0xE0FF:
                encoded.append(codepoint - 0xE000)
            else:
                encoded.extend(char.encode("utf-8"))
        try:
            return encoded.decode("utf-8")
        except UnicodeDecodeError:
            return encoded.decode("mbcs" if sys.platform == "win32" else "utf-8", errors="replace")
    if isinstance(value, list):
        return [_restore_lua_bytes(item) for item in value]
    if isinstance(value, dict):
        return {key: _restore_lua_bytes(item) for key, item in value.items()}
    return value


class ResolveBridge:
    """File-mailbox bridge shared by the desktop app and its Resolve Lua script."""

    def __init__(self) -> None:
        if sys.platform == "win32":
            data_root = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
        elif sys.platform == "darwin":
            data_root = Path.home() / "Library" / "Application Support"
        else:
            data_root = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
        self.directory = data_root / "DenoiseAssistant" / "ResolveBridge"
        self.directory.mkdir(parents=True, exist_ok=True)
        self.request_path = self.directory / "request.lua"
        self.response_path = self.directory / "response.json"
        self.heartbeat_path = self.directory / "heartbeat.txt"
        self.client_heartbeat_path = self.directory / "client_heartbeat.txt"
        self.launch_request_path = self.directory / "launch.request"
        self.launch_request_seen_path = self.directory / "launch.seen"
        self.watcher_status_path = self.directory / "watcher.status"
        self.script_status_path = self.directory / "script.status"
        self.progress_path = self.directory / "progress.json"
        self._request_lock = threading.Lock()

    @property
    def script_source(self) -> Path:
        roots = [Path(__file__).resolve().parent]
        if hasattr(sys, "_MEIPASS"):
            roots.append(Path(sys._MEIPASS))
        if getattr(sys, "frozen", False):
            executable_dir = Path(sys.executable).resolve().parent
            roots.extend((executable_dir, executable_dir.parent / "Resources"))
        candidates = [root / "resolve_integration" / "降噪助手.lua" for root in dict.fromkeys(roots)]
        return next((candidate for candidate in candidates if candidate.is_file()), candidates[0])

    @property
    def installed_script_path(self) -> Path:
        if sys.platform == "darwin":
            support = Path.home() / "Library" / "Application Support"
            return (support / "Blackmagic Design" / "DaVinci Resolve" / "Fusion" /
                    "Scripts" / "Utility" / "降噪助手-修复版.lua")
        if sys.platform == "win32":
            roaming = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
            return (roaming / "Blackmagic Design" / "DaVinci Resolve" / "Support" /
                    "Fusion" / "Scripts" / "Utility" / "降噪助手-修复版.lua")
        return (Path.home() / ".local" / "share" / "DaVinciResolve" / "Fusion" /
                "Scripts" / "Utility" / "降噪助手-修复版.lua")

    @property
    def legacy_console_script_path(self) -> Path:
        return self.installed_script_path.with_name("DenoiseAssistantConsole.lua")

    def rendered_script(self) -> str:
        source = self.script_source
        if not source.is_file():
            raise ResolveBridgeError(f"找不到随软件打包的 Resolve 脚本：{source}")
        template = source.read_text(encoding="utf-8")
        marker = "__DENOISE_MAILBOX_DIR__"
        if marker not in template:
            raise ResolveBridgeError("Resolve 脚本模板缺少通信目录标记。")
        launch_marker = "__DENOISE_LAUNCH_COMMAND__"
        if launch_marker not in template:
            raise ResolveBridgeError("Resolve 脚本模板缺少桌面助手启动标记。")
        if sys.platform == "darwin":
            if getattr(sys, "frozen", False):
                executable = Path(sys.executable).resolve()
                app_bundle = next((parent for parent in executable.parents if parent.suffix == ".app"), None)
                if app_bundle is None:
                    raise ResolveBridgeError("无法确定降噪助手的 macOS 应用路径。")
                command = f"/usr/bin/open -a {shlex.quote(str(app_bundle))}"
            else:
                launcher = Path(__file__).resolve().parent / "launch_assistant.pyw"
                command = ("nohup " + shlex.join([sys.executable, str(launcher)])
                           + " >/dev/null 2>&1 &")
        elif getattr(sys, "frozen", False):
            stable_launcher = Path(os.environ.get("DENOISE_ASSISTANT_LAUNCHER", ""))
            executable = stable_launcher if stable_launcher.is_file() else Path(sys.executable)
            command = f'start "" "{executable}"'
        else:
            pythonw = Path(sys.executable).with_name("pythonw.exe")
            executable = pythonw if pythonw.is_file() else Path(sys.executable)
            launcher = Path(__file__).resolve().parent / "launch_assistant.pyw"
            command = f'start "" "{executable}" "{launcher}"'
        return (template.replace(marker, _lua_quote(str(self.directory)))
                .replace(launch_marker, _lua_quote(command)))

    def touch_client(self) -> None:
        temporary = self.client_heartbeat_path.with_suffix(".tmp")
        try:
            temporary.write_text(str(time.time()), encoding="ascii")
            os.replace(temporary, self.client_heartbeat_path)
        except OSError:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass

    def clear_client(self) -> None:
        try:
            self.client_heartbeat_path.unlink(missing_ok=True)
        except OSError:
            pass

    def read_launch_request(self) -> str:
        try:
            return self.launch_request_path.read_text(encoding="ascii").strip()
        except (OSError, UnicodeDecodeError):
            return ""

    def mark_launch_request_seen(self, request: str | None = None) -> None:
        value = self.read_launch_request() if request is None else request
        if not value:
            return
        temporary = self.launch_request_seen_path.with_suffix(".tmp")
        try:
            temporary.write_text(value, encoding="ascii")
            os.replace(temporary, self.launch_request_seen_path)
        except OSError:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass

    def last_launch_request_seen(self) -> str:
        try:
            return self.launch_request_seen_path.read_text(encoding="ascii").strip()
        except (OSError, UnicodeDecodeError):
            return ""

    def set_watcher_status(self, status: str) -> None:
        try:
            self.watcher_status_path.write_text(status, encoding="ascii")
        except OSError:
            pass

    def get_watcher_status(self) -> str:
        try:
            return self.watcher_status_path.read_text(encoding="ascii").strip()
        except (OSError, UnicodeDecodeError):
            return ""

    def get_script_status(self) -> str:
        try:
            return self.script_status_path.read_text(encoding="ascii").strip()
        except (OSError, UnicodeDecodeError):
            return ""

    def script_is_current(self) -> bool:
        try:
            rendered = self.rendered_script()
            return (
                self.installed_script_path.read_text(encoding="utf-8") == rendered
                and not self.legacy_console_script_path.exists()
            )
        except (OSError, ResolveBridgeError):
            return False

    def install_script(self) -> Path:
        destination = self.installed_script_path
        destination.parent.mkdir(parents=True, exist_ok=True)
        rendered = self.rendered_script()
        destination.write_text(rendered, encoding="utf-8", newline="\n")
        self.legacy_console_script_path.unlink(missing_ok=True)
        return destination

    def is_connected(self, max_age: float = 6.0) -> bool:
        try:
            stamp = float(self.heartbeat_path.read_text(encoding="ascii").strip())
        except (OSError, ValueError):
            return False
        return 0 <= time.time() - stamp <= max_age

    def _read_progress(self, request_id: str) -> dict | None:
        try:
            payload = _restore_lua_bytes(json.loads(self.progress_path.read_text(encoding="ascii")))
        except (OSError, json.JSONDecodeError, UnicodeDecodeError):
            return None
        if payload.get("id") != request_id:
            return None
        return payload

    def request(
        self,
        action: str,
        payload: dict | None = None,
        *,
        timeout: float = 60.0,
        progress: Callable[[int | None, str], None] | None = None,
    ) -> dict:
        if not self.is_connected():
            raise ResolveBridgeError("DaVinci Resolve 尚未连接。请在 Resolve 的“工作区 → 脚本 → Utility”中运行“降噪助手”。")
        request_id = uuid.uuid4().hex
        request = {
            "id": request_id,
            "action": action,
            "payload": payload or {},
        }
        request_text = "return " + _lua_value(request) + "\n"
        temporary = self.request_path.with_suffix(".lua.tmp")

        with self._request_lock:
            try:
                self.progress_path.unlink(missing_ok=True)
                temporary.write_text(request_text, encoding="ascii", newline="\n")
                os.replace(temporary, self.request_path)
            except OSError as exc:
                raise ResolveBridgeError(f"无法向 Resolve 发送请求：{exc}") from exc

            started = time.monotonic()
            last_progress = None
            while time.monotonic() - started < timeout:
                try:
                    raw = self.response_path.read_text(encoding="ascii")
                    envelope = _restore_lua_bytes(json.loads(raw))
                except (OSError, json.JSONDecodeError, UnicodeDecodeError):
                    envelope = None
                if isinstance(envelope, dict) and envelope.get("id") == request_id:
                    try:
                        self.request_path.unlink(missing_ok=True)
                    except OSError:
                        pass
                    if not envelope.get("ok"):
                        raise ResolveBridgeError(str(envelope.get("error") or "Resolve 请求失败。"))
                    result = envelope.get("result")
                    return result if isinstance(result, dict) else {"value": result}

                if progress is not None:
                    update = self._read_progress(request_id)
                    if update is not None:
                        key = (update.get("progress"), update.get("stage"))
                        if key != last_progress:
                            last_progress = key
                            value = update.get("progress")
                            progress(value if isinstance(value, int) else None,
                                     str(update.get("stage") or "Resolve 正在处理"))

                if not self.is_connected(max_age=12.0):
                    raise ResolveBridgeError("Resolve 脚本连接中断。请在 Resolve 中重新运行“降噪助手”脚本。")
                time.sleep(0.15)

        raise ResolveBridgeError(f"Resolve 执行“{action}”超时。")
