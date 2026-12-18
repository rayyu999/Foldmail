"""Opt-in CI smoke check against public Releases. Never run downloaded installers."""
import hashlib
from pathlib import Path
import sys
import tempfile
import time

from desktop import updates


def verify_windows():
    from desktop import update_service
    # Exercise the installed download code as an old client, without touching the user's Downloads.
    updates.VERSION = "0.0.1"
    with tempfile.TemporaryDirectory() as raw:
        update_service._downloads = lambda: Path(raw)
        service = update_service.UpdateService("windows", None, None, None, lambda: False)
        release = service.request("checkUpdates", {})
        assert release["status"] == "available", release["status"]
        asset = service.release.asset
        state = service.request("downloadUpdate", {"version": release["version"]})
        received = 0
        while state["status"] == "downloading":
            assert received <= state["received"] <= asset.size
            received = state["received"]
            time.sleep(0.1)
            state = service.request("downloadStatus", {"id": state["id"]})
        assert state["status"] == "saved"
        saved = Path(raw) / asset.name
        assert saved.stat().st_size == asset.size
        assert hashlib.sha256(saved.read_bytes()).hexdigest() == asset.sha256
        assert "ZoneId=3" in Path(str(saved) + ":Zone.Identifier").read_text()
        print("Verified Windows download", asset.name, asset.size, asset.sha256)


def verify():
    stable = updates.check("stable", "windows")
    assert stable and not stable.prerelease and stable.asset
    print("Stable", stable.tag, stable.asset.name)
    for platform in updates.PLATFORMS:
        release = updates.check("preview", platform)
        assert release and release.asset, platform
        with tempfile.TemporaryFile() as stream:
            updates.download(release.asset, stream, lambda: False)
            assert stream.tell() == release.asset.size
            print("Verified", release.tag, release.asset.name, stream.tell(), "bytes")


if __name__ == "__main__":
    if sys.platform == "win32":
        verify_windows()
    else:
        verify()
