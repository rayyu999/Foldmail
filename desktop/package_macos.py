"""Assemble the arm64 .app from pinned native releases. No compiler or pip required."""
import argparse
import hashlib
import json
import plistlib
import shutil
import subprocess
import tarfile
import tempfile
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
PROJECT = HERE.parent
IDENTIFIER = "com.foldmail.desktop"
RUNTIME = json.loads((HERE / "runtime.json").read_text())
INFO = {
    "CFBundleInfoDictionaryVersion": "6.0",
    "CFBundleIdentifier": IDENTIFIER,
    "CFBundleDisplayName": "Foldmail",
    "CFBundleName": "Foldmail",
    "CFBundleExecutable": "Foldmail",
    "CFBundleIconFile": "Foldmail.icns",
    "CFBundlePackageType": "APPL",
    "CFBundleDevelopmentRegion": "zh_CN",
    "CFBundleLocalizations": ["zh_CN", "en"],
    "CFBundleShortVersionString": "0.3.6",
    "CFBundleVersion": "15",
    "NSHighResolutionCapable": True,
    "NSPrincipalClass": "NSApplication",
    "NSLocalNetworkUsageDescription": "迁移邮箱时，Foldmail 需要通过局域网连接你选择的另一台设备。",
    "NSSupportsAutomaticGraphicsSwitching": True,
    "LSMinimumSystemVersion": "13.0",
    "LSMultipleInstancesProhibited": True,
    "LSEnvironment": {"PYTHONNOUSERSITE": "1", "PYTHONDONTWRITEBYTECODE": "1"},
    "PyExecutableName": "python",
    "PyMainFileNames": ["__boot__"],
    "PyResourcePackages": ["lib/python3.12", "lib/python3.12/lib-dynload", "lib/python3.12/site-packages"],
    "PyRuntimeLocations": ["@executable_path/../Frameworks/libpython3.12.dylib"],
}


def fetch(cache):
    cache.mkdir(parents=True, exist_ok=True)
    for name, source in RUNTIME.items():
        dest = cache / name
        if not dest.is_file():
            subprocess.run(["curl", "--proto", "=https", "--proto-redir", "=https", "-fsSL",
                            "--retry", "3", "--max-time", "240", source["url"], "-o", str(dest)], check=True)
        if hashlib.sha256(dest.read_bytes()).hexdigest() != source["sha256"]:
            raise SystemExit(f"下载摘要不匹配，请清理缓存中的 {name}。")


def sign(path):
    subprocess.run(["/usr/bin/codesign", "--force", "--sign", "-", "--timestamp=none", str(path)],
                   check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)


def package(output, cache, work):
    fetch(cache)
    with tarfile.open(cache / "python.tar.gz") as archive:
        archive.extractall(work, filter="data")
    lib = work / "python" / "lib"
    bundle = work / "Foldmail.app"
    contents = bundle / "Contents"
    mac, frameworks, resources = (contents / name for name in ("MacOS", "Frameworks", "Resources"))
    for directory in (mac, frameworks, resources):
        directory.mkdir(parents=True)
    (contents / "Info.plist").write_bytes(plistlib.dumps(INFO))
    (contents / "PkgInfo").write_bytes(b"APPL????")
    with zipfile.ZipFile(cache / "py2app.whl") as archive:
        for stub, target in [("main-arm64", "Foldmail"), ("secondary-arm64", "python")]:
            binary = mac / target
            binary.write_bytes(archive.read("py2app/apptemplate/prebuilt/" + stub))
            binary.chmod(0o755)
        license_path = next(n for n in archive.namelist() if n.endswith("/LICENSE.txt"))
        (resources / "py2app-LICENSE.txt").write_bytes(archive.read(license_path))
    shutil.copyfile(lib / "libpython3.12.dylib", frameworks / "libpython3.12.dylib")
    stdlib = resources / "lib" / "python3.12"
    shutil.copytree(lib / "python3.12", stdlib, ignore=shutil.ignore_patterns(
        "__pycache__", "*.pyc", "site-packages", "ensurepip", "idlelib", "tkinter", "_tkinter.*",
        "turtledemo", "test", "config-3.12-darwin"))
    for wheel in RUNTIME:
        if wheel.endswith(".whl") and wheel != "py2app.whl":
            with zipfile.ZipFile(cache / wheel) as archive:
                archive.extractall(stdlib / "site-packages")
    for path in (stdlib / "site-packages").rglob("*.so"):
        path.chmod(0o755)
    for name in ("app.py", "providers.py", "mail_content.py", "mail_images.py", "mail_reader.py", "rich_parser.py"):
        shutil.copyfile(PROJECT / name, resources / name)
    shutil.copyfile(PROJECT / ".env.example", resources / "settings.example")
    shutil.copyfile(HERE / "boot.py", resources / "__boot__.py")
    shutil.copyfile(HERE / "Foldmail.icns", resources / "Foldmail.icns")
    (resources / "desktop").mkdir()
    for name in ("__init__.py", "main.py", "service.py", "image_network.py", "mailbox.py", "vault.py",
                 "receiving.py", "transfer.py", "transfer_transport.py",
                 "version.py", "updates.py", "update_service.py", "release_page.py"):
        shutil.copyfile(HERE / name, resources / "desktop" / name)
    for asset in (PROJECT / "public").rglob("*"):
        if asset.is_symlink() or asset.name.startswith("."):
            continue
        if asset.is_file() and asset.suffix in {".js", ".css", ".html", ".svg", ".jpg", ".txt"}:
            dest = resources / asset.relative_to(PROJECT)
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(asset, dest)
    page = resources / "public/index.html"
    policy = ("default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
              "img-src 'self' data:; base-uri 'none'; form-action 'none'; frame-src 'none'")
    page.write_text(page.read_text(encoding="utf-8").replace("<head>",
                    f'<head>\n  <meta http-equiv="Content-Security-Policy" content="{policy}">'), encoding="utf-8")
    for binary in [*stdlib.rglob("*.so"), frameworks / "libpython3.12.dylib", mac / "python"]:
        sign(binary)
    sign(bundle)
    subprocess.run(["/usr/bin/codesign", "--verify", "--deep", "--strict", str(bundle)], check=True)
    if output.exists():
        info = plistlib.loads((output / "Contents/Info.plist").read_bytes())
        if output.is_symlink() or info.get("CFBundleIdentifier") != IDENTIFIER:
            raise SystemExit("目标位置已有其他应用，已停止写入。")
        # Only replace this project's generated output after the new copy is signed.
        output.rename(work / "previous.app")
    bundle.rename(output)
    print(output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--cache", type=Path, default=Path.home() / "Library/Caches/Foldmail/packaging")
    args = parser.parse_args()
    target = PROJECT / "dist" / "Foldmail.app"
    target.parent.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        package(target, args.cache, Path(tmp))
