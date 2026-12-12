from __future__ import annotations

import argparse
import hashlib
import os
import platform
import shutil
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path

from PyInstaller.__main__ import run


ROOT = Path(__file__).resolve().parent
APP_NAME = "降噪助手"
DEEPFILTER_VERSION = "0.5.6"
YT_DLP_VERSION = "2026.10.26"
DENO_VERSION = "2.9.8"
YT_DLP_URL = (
    "https://github.com/yt-dlp/yt-dlp/releases/download/2026.10.26/yt-dlp_macos"
)
YT_DLP_SHA256 = "0f922c15ccc0b83eefa1c8bc9104e434318c4bf16e408e1ee93b7745a6efe0aa"
DENO_SHA256 = {
    "aarch64-apple-darwin": "9f0bf660393da2eaff044cdc7444cb08c73f235849b61d224d825a194ce7c98e",
    "x86_64-apple-darwin": "4b2f5edd2639b7470f034238b321d7002d8dfb4726d8558f52c17afac370eb2c",
}


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def download(url: str, destination: Path, expected_sha256: str | None = None) -> None:
    if expected_sha256 and destination.is_file() and sha256(destination) == expected_sha256:
        return
    destination.parent.mkdir(parents=True, exist_ok=True)
    partial = destination.with_suffix(destination.suffix + ".partial")
    partial.unlink(missing_ok=True)
    request = urllib.request.Request(url, headers={"User-Agent": "DenoiseAssistant-builder"})
    print(f"Downloading {destination.name}", flush=True)
    try:
        with urllib.request.urlopen(request, timeout=90) as response, partial.open("wb") as output:
            shutil.copyfileobj(response, output, 1024 * 1024)
        actual = sha256(partial)
        if expected_sha256 and actual != expected_sha256:
            raise RuntimeError(f"SHA-256 mismatch for {destination.name}: {actual}")
        partial.replace(destination)
    finally:
        partial.unlink(missing_ok=True)


def prepare_tools(target: str, dependency_dir: Path) -> tuple[Path, Path, Path]:
    deep_filter = dependency_dir / "deep-filter"
    deep_filter_url = (
        "https://github.com/Rikorose/DeepFilterNet/releases/download/"
        f"v{DEEPFILTER_VERSION}/deep-filter-{DEEPFILTER_VERSION}-{target}"
    )
    # The upstream DeepFilterNet release does not publish checksums for its CLI assets.
    download(deep_filter_url, deep_filter)

    yt_dlp = dependency_dir / "yt-dlp_macos"
    download(YT_DLP_URL, yt_dlp, YT_DLP_SHA256)

    deno = dependency_dir / "deno"
    deno_zip = dependency_dir / f"deno-{target}.zip"
    deno_url = f"https://github.com/denoland/deno/releases/download/v{DENO_VERSION}/deno-{target}.zip"
    download(deno_url, deno_zip, DENO_SHA256[target])
    with zipfile.ZipFile(deno_zip) as archive:
        member = next((name for name in archive.namelist() if Path(name).name == "deno"), None)
        if member is None:
            raise RuntimeError("Deno archive did not contain the deno executable.")
        deno.write_bytes(archive.read(member))

    for executable in (deep_filter, yt_dlp, deno):
        executable.chmod(executable.stat().st_mode | 0o111)
    return deep_filter, yt_dlp, deno


def add_data(args: list[str], source: Path, destination: str) -> None:
    if not source.exists():
        raise RuntimeError(f"Required package input is missing: {source}")
    args.extend(("--add-data", f"{source}:{destination}"))


def build(target: str) -> Path:
    if sys.platform != "darwin":
        raise SystemExit("Build the macOS app on a macOS runner.")
    machine = platform.machine().lower()
    expected_machine = "arm64" if target.startswith("aarch64-") else "x86_64"
    if machine not in {expected_machine, "aarch64" if expected_machine == "arm64" else "amd64"}:
        raise SystemExit(f"Runner architecture {machine!r} does not match target {target!r}.")

    build_dir = ROOT / "build" / f"macos-{expected_machine}"
    dependency_dir = build_dir / "dependencies"
    dist_dir = ROOT / "dist"
    app_path = dist_dir / f"{APP_NAME}.app"
    build_dir.mkdir(parents=True, exist_ok=True)
    dist_dir.mkdir(parents=True, exist_ok=True)
    deep_filter, yt_dlp, deno = prepare_tools(target, dependency_dir)

    data_files = [
        (ROOT / "vendor_new" / "tkinterdnd2", "vendor_new/tkinterdnd2"),
        (ROOT / "vendor_new" / "tkinterdnd2-0.6.4.dist-info" / "licenses" / "LICENSE",
         "licenses/TkinterDnD2-LICENSE.txt"),
        (deep_filter, "tools"),
        (yt_dlp, "tools"),
        (deno, "tools"),
        (ROOT / "resolve_integration" / "降噪助手.lua", "resolve_integration"),
        (ROOT / "licenses" / "yt-dlp-LICENSE.txt", "licenses"),
        (ROOT / "licenses" / "yt-dlp-THIRD_PARTY_LICENSES.txt", "licenses"),
        (ROOT / "licenses" / "deno-LICENSE.txt", "licenses"),
        (ROOT / "THIRD_PARTY_NOTICES.md", "licenses"),
    ]
    for source, _destination in data_files:
        if not source.exists():
            raise SystemExit(f"Required package input is missing: {source}")

    shutil.rmtree(app_path, ignore_errors=True)
    args = [
        str(ROOT / "launch_assistant.pyw"),
        "--noconfirm", "--clean", "--onedir", "--windowed",
        "--name", APP_NAME,
        "--osx-bundle-identifier", "com.zy2589.denoiseassistant",
        "--distpath", str(dist_dir),
        "--workpath", str(build_dir / "pyinstaller"),
        "--specpath", str(build_dir / "pyinstaller"),
        "--paths", str(ROOT / "vendor_new"),
        "--hidden-import=tkinter", "--hidden-import=tkinter.ttk",
        "--hidden-import=tkinter.filedialog", "--hidden-import=tkinter.font",
        "--hidden-import=tkinter.messagebox", "--hidden-import=mimetypes",
    ]
    for source, destination in data_files:
        add_data(args, source, destination)
    run(args)

    if not app_path.is_dir():
        raise RuntimeError(f"PyInstaller did not create the expected app bundle: {app_path}")
    return app_path


def package(app_path: Path, target: str) -> tuple[Path, Path]:
    arch = "Apple-Silicon" if target.startswith("aarch64-") else "Intel"
    dmg_path = ROOT / "dist" / f"{APP_NAME}-macOS-{arch}.dmg"
    zip_path = ROOT / "dist" / f"{APP_NAME}-macOS-{arch}.zip"
    subprocess.run(
        ["hdiutil", "create", "-quiet", "-volname", APP_NAME, "-srcfolder", str(app_path),
         "-format", "UDZO", "-ov", str(dmg_path)],
        check=True,
    )
    subprocess.run(
        ["ditto", "-c", "-k", "--sequesterRsrc", "--keepParent", str(app_path), str(zip_path)],
        check=True,
    )
    for archive in (dmg_path, zip_path):
        checksum_path = archive.with_suffix(archive.suffix + ".sha256")
        checksum_path.write_text(f"{sha256(archive)}  {archive.name}\n", encoding="utf-8")
    return dmg_path, zip_path


def main() -> None:
    parser = argparse.ArgumentParser(description="Build a native macOS Denoise Assistant app.")
    parser.add_argument("--target", choices=tuple(DENO_SHA256), required=True)
    args = parser.parse_args()
    app_path = build(args.target)
    outputs = package(app_path, args.target)
    print("Created macOS distributions:")
    for output in outputs:
        print(f"  {output}")


if __name__ == "__main__":
    main()
