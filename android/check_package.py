"""Check staged release contents without starting the app."""
from io import BytesIO
from pathlib import Path
import sys
from zipfile import ZipFile

with ZipFile(sys.argv[1]) as apk:
    names = apk.namelist()
    for abi in ("arm64-v8a", "x86_64"):
        assert f"lib/{abi}/libpython3.12.so" in names
    for file in ("index.html", "desktop.js", "ui.js", "mail-body.js", "rich-mail.js", "store.js", "accounts.js",
                 "updates.js", "updates.css"):
        assert apk.read("assets/" + file) == (Path("../public") / file).read_bytes()
    packages = [item for item in names if item.startswith("assets/chaquopy/app.")]
    assert len(packages) == 1, packages
    with ZipFile(BytesIO(apk.read(packages[0]))) as source:
        modules = {str(Path(name).with_suffix("")) for name in source.namelist() if not name.endswith("/")}
        expected = {"android_backend", "mail_reader", "rich_parser", "mail_images", "app", "providers", "mail_content",
                    "desktop/__init__", "desktop/mailbox", "desktop/service",
                    "desktop/version", "desktop/updates", "desktop/release_page", "desktop/update_service"}
        assert modules == expected, modules
    assert not any(n.endswith((".vault", ".env", ".jks", ".keystore", ".apk")) for n in names)
    print("Verified both architectures, release-only Python modules and bundled UI.")
