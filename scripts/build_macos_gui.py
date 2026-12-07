from __future__ import annotations

import argparse
import hashlib
import io
import plistlib
import stat
import tarfile
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.request import Request, urlopen

UV_VERSION = "0.13.13"
UV_ARCHIVES = {
    "arm64": ("aarch64", "9e859ab62a9ad9a37ad8f33bb6982fd1529f1d6cd166355b77eb30fec703a5e5"),
    "x86_64": ("x86_64", "3d03adbdd9f943190a6cc21042396d084f5389a2f2fdeea947616ed8f39d90f5"),
}


def download_uv(item: tuple[str, tuple[str, str]]) -> tuple[str, dict[str, bytes]]:
    target, (arch, expected) = item
    triplet = f"uv-{arch}-apple-darwin"
    url = f"https://github.com/astral-sh/uv/releases/download/{UV_VERSION}/{triplet}.tar.gz"
    with urlopen(Request(url, headers={"User-Agent": "Moodle Notifier bundle builder"}), timeout=60) as response:
        content = response.read()
    if hashlib.sha256(content).hexdigest() != expected:
        raise ValueError(f"Checksum mismatch for {triplet}")
    files = {}
    with tarfile.open(fileobj=io.BytesIO(content), mode="r:gz") as archive:
        for member in archive.getmembers():
            name = Path(member.name).name
            if member.isfile() and (name == "uv" or name.startswith("LICENSE")):
                with archive.extractfile(member) as file:
                    files[name] = file.read()
    return target, files


def uv_license(name: str) -> bytes:
    url = f"https://raw.githubusercontent.com/astral-sh/uv/{UV_VERSION}/{name}"
    with urlopen(url, timeout=30) as response:
        return response.read()


def write_file(zip_file: zipfile.ZipFile, name: str, data: bytes, *, executable: bool = False) -> None:
    info = zipfile.ZipInfo(name)
    info.create_system = 3
    info.external_attr = (stat.S_IFREG | (0o755 if executable else 0o644)) << 16
    zip_file.writestr(info, data, compress_type=zipfile.ZIP_DEFLATED)


def build(wheel: Path, output: Path) -> None:
    bundle = "Moodle Notifier.app/Contents"
    resources = f"{bundle}/Resources"
    launcher = Path(__file__).with_name("macos_launcher.sh").read_bytes().replace(b"\r\n", b"\n")
    info = plistlib.dumps({
        "CFBundleIdentifier": "dev.b3mug1.moodle-notifier",
        "CFBundleName": "Moodle Notifier",
        "CFBundleDisplayName": "Moodle Notifier",
        "CFBundlePackageType": "APPL",
        "CFBundleExecutable": "MoodleNotifier",
        "CFBundleShortVersionString": "0.1.0",
        "CFBundleVersion": "1",
        "LSMinimumSystemVersion": "14.0",
    })
    output.parent.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(max_workers=4) as pool:
        downloads = pool.map(download_uv, UV_ARCHIVES.items())
        license_names = ("LICENSE-APACHE", "LICENSE-MIT")
        licenses = dict(zip(license_names, pool.map(uv_license, license_names), strict=True))
        binaries = dict(downloads)
    with zipfile.ZipFile(output, "w") as zip_file:
        write_file(zip_file, f"{bundle}/Info.plist", info)
        write_file(zip_file, f"{bundle}/MacOS/MoodleNotifier", launcher, executable=True)
        write_file(zip_file, f"{resources}/{wheel.name}", wheel.read_bytes())
        for name, content in licenses.items():
            write_file(zip_file, f"{resources}/uv-{name}", content)
        for arch, entries in binaries.items():
            write_file(zip_file, f"{resources}/uv-{arch}", entries["uv"], executable=True)
            for name, content in entries.items():
                if name.startswith("LICENSE"):
                    write_file(zip_file, f"{resources}/uv-{arch}-{name}", content)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Build a macOS Finder ZIP on any platform")
    parser.add_argument("wheel", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    build(args.wheel, args.output)
