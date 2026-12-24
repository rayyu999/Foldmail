"""Check staged release contents without starting the app."""
from io import BytesIO
from pathlib import Path
import sys
from zipfile import ZipFile

with ZipFile(sys.argv[1]) as apk:
    names = apk.namelist()
    for abi in ("arm64-v8a", "x86_64"):
        assert f"lib/{abi}/libpython3.12.so" in names
    for file in ("index.html", "desktop.js", "ui.js", "mail-body.js", "rich-mail.js", "categories.js", "store.js",
                 "accounts.js", "updates.js", "updates.css", "transfer.js", "transfer-qr.js", "transfer.css"):
        assert apk.read("assets/" + file) == (Path("../public") / file).read_bytes()
    assert "assets/zxing.min.js" not in names
    assert apk.read("assets/transfer-licenses.txt") == Path("app/src/main/assets/transfer-licenses.txt").read_bytes()
    # Release builds do not shrink or obfuscate classes. Verify the decoder and camera shipped.
    required = {b"Lcom/google/zxing/qrcode/QRCodeReader;", b"Landroidx/camera/view/LifecycleCameraController;",
                b"Lcom/foldmail/android/MailJob;", b"Lcom/foldmail/android/MailNotifications;",
                b"Lcom/foldmail/android/TransferScanner;", b"Lcom/foldmail/android/TransferNetwork;"}
    for name in names:
        if name.startswith("classes") and name.endswith(".dex"):
            dex = apk.read(name)
            required = {item for item in required if item not in dex}
    assert not required, required
    packages = [item for item in names if item.startswith("assets/chaquopy/app.")]
    assert len(packages) == 1, packages
    with ZipFile(BytesIO(apk.read(packages[0]))) as source:
        modules = {str(Path(name).with_suffix("")) for name in source.namelist() if not name.endswith("/")}
        expected = {"android_backend", "mail_reader", "rich_parser", "mail_images", "app", "providers", "mail_content",
                    "desktop/__init__", "desktop/mailbox", "desktop/service", "desktop/receiving", "desktop/transfer",
                    "desktop/transfer_transport",
                    "desktop/version", "desktop/updates", "desktop/release_page", "desktop/update_service"}
        assert modules == expected, modules
    assert not any(n.endswith((".vault", ".env", ".jks", ".keystore", ".apk")) for n in names)
    print("Verified both architectures, Python modules, native QR scanner, licenses and bundled UI.")
