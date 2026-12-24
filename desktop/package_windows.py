"""Build a per-user x64 installer on a Windows runner with .NET 4.8 and Inno Setup."""
import hashlib
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from urllib.request import urlopen
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
HOST = ROOT / "windows"
DIST = ROOT / "dist"
BUNDLE = DIST / "Foldmail"
INSTALLER = DIST / "Foldmail-0.3.6-Windows-x64-Setup.exe"
DISPLAY_VERSION = re.search(r'^VERSION = "([^"]+)"', (ROOT / "desktop/version.py").read_text(encoding="utf-8"), re.M).group(1)
COMPONENTS = {
    "python.zip": (
        "https://www.python.org/ftp/python/3.14.11/python-3.14.11-embed-amd64.zip",
        "52b9775fe08eb7344068fb2ea161482cd78fdccbbe921603271cd60aaaec5964"),
    "webview.zip": (
        "https://api.nuget.org/v3-flatcontainer/microsoft.web.webview2/1.0.3650.58/"
        "microsoft.web.webview2.1.0.3650.58.nupkg",
        "911a472128c82ac8baa0c486c23342cc9dd6e7dc50d754e676726642ca065c60"),
    "cryptography.whl": (
        "https://files.pythonhosted.org/packages/18/83/bf4889a36372945397435ab22b9129de03c8c3c6ae5f511fdb160e97797f/"
        "cryptography-51.0.1-cp311-abi3-win_amd64.whl",
        "4cff43c6fde29acf0466adca952a9be5832e08fc4486d2e2bc500578b15c4854"),
    "cffi.whl": (
        "https://files.pythonhosted.org/packages/a7/06/1c3e01e3ba14c39f6d10bfbac52753b7e22259e38088e5cfe1d704918690/"
        "cffi-2.1.1-cp314-cp314-win_amd64.whl",
        "3222ba5d678f80a030e6afbcc33dc1ae5cb45facabb61cee2c7016b8432fde48"),
    "pycparser.whl": (
        "https://files.pythonhosted.org/packages/b6/ae/315bbeee126a769cbde43cf4908acb4b40408d8bf8bbf334dd7368d8dadf/"
        "pycparser-3.12-py3-none-any.whl",
        "a076f3f489b39b43ed13563a1dafe42447445bec2e294154ec5c57fcdda4c85e"),
}


def fetch(directory):
    for filename, (url, expected) in COMPONENTS.items():
        file = directory / filename
        with urlopen(url, timeout=90) as stream, file.open("wb") as output:
            shutil.copyfileobj(stream, output)
        if hashlib.sha256(file.read_bytes()).hexdigest() != expected:
            raise SystemExit(f"Integrity check failed for {filename}")


def assemble(directory):
    runtime = BUNDLE / "runtime"
    with ZipFile(directory / "python.zip") as package:
        package.extractall(runtime)
    for filename in COMPONENTS:
        if filename.endswith(".whl"):
            with ZipFile(directory / filename) as package:
                # Keep all distribution metadata, including third-party licenses.
                if not any(".dist-info/" in name and Path(name).name == "LICENSE" for name in package.namelist()):
                    raise SystemExit(f"Missing license for {filename}")
                package.extractall(runtime)
    # Explicit sys.path: no current directory, environment overrides or site packages.
    (runtime / "python314._pth").write_text("python314.zip\n.\n../backend\n", encoding="ascii")
    with ZipFile(directory / "webview.zip") as package:
        for name in ("Core", "WinForms"):
            library = f"Microsoft.Web.WebView2.{name}.dll"
            (BUNDLE / library).write_bytes(package.read("lib/net462/" + library))
        (BUNDLE / "WebView2Loader.dll").write_bytes(package.read("runtimes/win-x64/native/WebView2Loader.dll"))
        (BUNDLE / "WebView2-LICENSE.txt").write_bytes(package.read("LICENSE.txt"))
    backend = BUNDLE / "backend"
    (backend / "desktop").mkdir(parents=True)
    for name in ("app.py", "providers.py", "mail_content.py", "mail_images.py", "mail_reader.py",
                 "rich_parser.py", "desktop/__init__.py", "desktop/service.py", "desktop/image_network.py",
                 "desktop/receiving.py", "desktop/transfer.py", "desktop/transfer_transport.py",
                 "desktop/version.py", "desktop/updates.py", "desktop/release_page.py", "desktop/update_service.py",
                 "desktop/mailbox.py", "desktop/windows_vault.py", "desktop/windows_main.py"):
        shutil.copyfile(ROOT / name, backend / name)
    shutil.copyfile(ROOT / ".env.example", backend / "settings.example")
    for asset in (ROOT / "public").rglob("*"):
        if not asset.is_file() or asset.is_symlink() or asset.name.startswith("."):
            continue
        if asset.suffix in {".js", ".css", ".html", ".svg", ".jpg", ".txt"}:
            target = BUNDLE / asset.relative_to(ROOT)
            target.parent.mkdir(exist_ok=True, parents=True)
            shutil.copyfile(asset, target)
    page = BUNDLE / "public/index.html"
    policy = ("default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
              "img-src 'self' data:; base-uri 'none'; form-action 'none'; frame-src 'none'")
    page.write_text(page.read_text(encoding="utf-8").replace("<head>",
                    f'<head>\n  <meta http-equiv="Content-Security-Policy" content="{policy}">'), encoding="utf-8")


def main():
    if sys.platform != "win32":
        raise SystemExit("Build the Windows installer on Windows.")
    inno = shutil.which("ISCC.exe") or Path(os.environ["ProgramFiles(x86)"]) / "Inno Setup 6/ISCC.exe"
    csc = Path(os.environ["SystemRoot"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    if not Path(inno).is_file() or not csc.is_file():
        raise SystemExit("Install Inno Setup 6 and .NET Framework 4.8 to build Foldmail.")
    with tempfile.TemporaryDirectory() as temp:
        fetch(Path(temp))
        # Never include leftovers from another build or a local settings file.
        BUNDLE.mkdir(parents=True, exist_ok=False)
        assemble(Path(temp))
    subprocess.run([str(csc), "/nologo", "/codepage:65001", "/target:winexe", "/platform:x64",
                    "/optimize+", "/out:Foldmail.exe", "/win32icon:" + str(HOST / "Foldmail.ico"),
                    "/reference:System.Windows.Forms.dll", "/reference:System.Drawing.dll",
                    "/reference:Microsoft.Web.WebView2.Core.dll", "/reference:Microsoft.Web.WebView2.WinForms.dll",
                    str(HOST / "Foldmail.cs")], cwd=BUNDLE, check=True)
    subprocess.run([str(inno), "/Qp", "/DAppDisplayVersion=" + DISPLAY_VERSION, str(HOST / "Foldmail.iss")], check=True)
    digest = hashlib.sha256(INSTALLER.read_bytes()).hexdigest()
    (DIST / "SHA256SUMS.txt").write_text(f"{digest}  {INSTALLER.name}\n", encoding="ascii", newline="\n")
    print(INSTALLER.name, digest)


if __name__ == "__main__":
    main()
