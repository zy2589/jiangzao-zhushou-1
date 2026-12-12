from __future__ import annotations

import ctypes
import os
import subprocess
import sys
import traceback
import time
from datetime import datetime
from pathlib import Path


_INSTANCE_MUTEX = None
_WATCHER_MUTEX = None


def _app_data_dir() -> Path:
    if sys.platform == "win32":
        root = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
    elif sys.platform == "darwin":
        root = Path.home() / "Library" / "Application Support"
    else:
        root = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
    return root / "DenoiseAssistant"


def _create_mutex(name: str) -> tuple[object | None, bool]:
    if os.name != "nt":
        return object(), False
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
    kernel32.CreateMutexW.restype = ctypes.c_void_p
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    ctypes.set_last_error(0)
    mutex = kernel32.CreateMutexW(None, False, name)
    if not mutex:
        return None, False
    if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
        kernel32.CloseHandle(mutex)
        return None, True
    return mutex, False


def _command(watcher: bool) -> list[str]:
    if getattr(sys, "frozen", False):
        return [sys.executable, "--watcher" if watcher else "--launched-by-watcher"]
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    executable = pythonw if pythonw.is_file() else Path(sys.executable)
    return [str(executable), str(Path(__file__).resolve()),
            "--watcher" if watcher else "--launched-by-watcher"]


def register_watcher_autostart() -> bool:
    if os.name != "nt":
        return False
    try:
        import winreg

        key_path = r"Software\Microsoft\Windows\CurrentVersion\Run"
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_SET_VALUE) as key:
            winreg.SetValueEx(key, "DenoiseAssistantWatcher", 0, winreg.REG_SZ,
                              subprocess.list2cmdline(_command(True)))
        return True
    except OSError:
        return False


def remove_watcher_autostart() -> bool:
    if os.name != "nt":
        return False
    try:
        import winreg

        key_path = r"Software\Microsoft\Windows\CurrentVersion\Run"
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_SET_VALUE) as key:
                winreg.DeleteValue(key, "DenoiseAssistantWatcher")
        except FileNotFoundError:
            pass
        from resolve_bridge import ResolveBridge

        bridge = ResolveBridge()
        bridge.set_watcher_status("stopping")
        (bridge.directory / "watcher.disabled").write_text("disabled", encoding="ascii")
        (bridge.directory / "watcher.stop").write_text("stop", encoding="ascii")
        return True
    except OSError:
        return False


def _start_hidden(command: list[str]) -> bool:
    try:
        subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return True
    except OSError:
        return False


def ensure_watcher() -> None:
    from resolve_bridge import ResolveBridge

    bridge = ResolveBridge()
    disabled_path = bridge.directory / "watcher.disabled"
    if disabled_path.exists():
        bridge.set_watcher_status("disabled")
        return
    stop_path = bridge.directory / "watcher.stop"
    try:
        stop_path.unlink(missing_ok=True)
    except OSError:
        pass
    bridge.mark_launch_request_seen()
    registered = register_watcher_autostart()
    started = _start_hidden(_command(True))
    if registered and started:
        state = "ready"
    elif started:
        state = "session_only"
    elif registered:
        state = "login_only"
    else:
        state = "failed"
    bridge.set_watcher_status(state)


def enable_watcher() -> None:
    from resolve_bridge import ResolveBridge

    bridge = ResolveBridge()
    try:
        (bridge.directory / "watcher.disabled").unlink(missing_ok=True)
    except OSError:
        pass
    try:
        if not bridge.script_is_current():
            bridge.install_script()
    except OSError:
        bridge.set_watcher_status("script_install_failed")
        return
    ensure_watcher()


def watcher_main() -> None:
    global _WATCHER_MUTEX
    _WATCHER_MUTEX, already_running = _create_mutex("Local\\DenoiseAssistant.ResolveWatcher")
    if already_running or _WATCHER_MUTEX is None:
        return
    try:
        from resolve_bridge import ResolveBridge

        bridge = ResolveBridge()
        if not bridge.get_watcher_status():
            bridge.set_watcher_status("running")
        last_request = bridge.last_launch_request_seen()
        stop_path = bridge.directory / "watcher.stop"
        while True:
            if stop_path.exists():
                try:
                    stop_path.unlink()
                except OSError:
                    pass
                break
            request = bridge.read_launch_request()
            if request and request != last_request:
                last_request = request
                bridge.mark_launch_request_seen(request)
                if not _start_hidden(_command(False)):
                    bridge.set_watcher_status("launch_failed")
            time.sleep(0.25)
    except Exception:
        return


def bring_existing_assistant_forward() -> None:
    if sys.platform != "win32":
        return
    try:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        enum_windows = user32.EnumWindows
        callback_type = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_ssize_t)
        enum_windows.argtypes = [callback_type, ctypes.c_ssize_t]
        enum_windows.restype = ctypes.c_int
        user32.IsWindowVisible.argtypes = [ctypes.c_void_p]
        user32.IsWindowVisible.restype = ctypes.c_int
        user32.GetWindowTextLengthW.argtypes = [ctypes.c_void_p]
        user32.GetWindowTextLengthW.restype = ctypes.c_int
        user32.GetWindowTextW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int]
        user32.ShowWindow.argtypes = [ctypes.c_void_p, ctypes.c_int]
        user32.SetForegroundWindow.argtypes = [ctypes.c_void_p]

        def visit(hwnd, _lparam):
            if not user32.IsWindowVisible(hwnd):
                return True
            length = user32.GetWindowTextLengthW(hwnd)
            if length <= 0:
                return True
            title = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, title, length + 1)
            if title.value == "降噪助手":
                user32.ShowWindow(hwnd, 9)
                user32.SetForegroundWindow(hwnd)
                return 0
            return 1

        callback = callback_type(visit)
        enum_windows(callback, 0)
    except Exception:
        pass


def acquire_single_instance() -> bool:
    global _INSTANCE_MUTEX
    if sys.platform == "darwin":
        try:
            import fcntl

            lock_dir = _app_data_dir()
            lock_dir.mkdir(parents=True, exist_ok=True)
            lock_file = (lock_dir / "app.lock").open("a+")
            try:
                fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                lock_file.close()
                return False
            _INSTANCE_MUTEX = lock_file
        except OSError:
            return True
        return True
    if os.name != "nt":
        return True
    mutex, already_running = _create_mutex("Local\\DenoiseAssistant.SingleInstance")
    if already_running:
        bring_existing_assistant_forward()
        return False
    if mutex is None:
        return True
    _INSTANCE_MUTEX = mutex
    return True


def main() -> None:
    if "--watcher" in sys.argv[1:]:
        watcher_main()
        return
    if "--remove-watcher" in sys.argv[1:]:
        remove_watcher_autostart()
        return
    if "--enable-watcher" in sys.argv[1:]:
        enable_watcher()
        return
    if not acquire_single_instance():
        return
    if sys.platform == "win32" and "--launched-by-watcher" not in sys.argv[1:]:
        try:
            ensure_watcher()
        except Exception:
            pass
    try:
        # Import from the entry point so PyInstaller can collect the app's
        # standard-library and tkinterdnd2 dependencies into the package.
        from denoise_assistant import main as start_app

        start_app()
    except Exception:
        details = traceback.format_exc()
        log_dir = _app_data_dir()
        log_path = log_dir / "startup.log"
        try:
            log_dir.mkdir(parents=True, exist_ok=True)
            with log_path.open("a", encoding="utf-8") as log:
                log.write(f"\n[{datetime.now().isoformat(timespec='seconds')}]\n{details}\n")
        except OSError:
            pass
        try:
            if sys.platform == "win32":
                ctypes.windll.user32.MessageBoxW(
                    0,
                    f"降噪助手没有启动成功。\n\n错误日志：{log_path}\n\n{details[-2200:]}",
                    "降噪助手 - 启动失败",
                    0x10,
                )
            elif sys.platform == "darwin":
                subprocess.run([
                    "osascript", "-e",
                    'display dialog "降噪助手没有启动成功，请查看日志文件。" buttons {"好"} with icon stop',
                ], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except Exception:
            pass


if __name__ == "__main__":
    main()
