"""Opt-in CI smoke check against public Releases. Never open downloaded installers."""
import tempfile

from desktop import updates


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
    verify()
