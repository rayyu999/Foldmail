"""Release identities. Android can ship independently of the desktop apps."""
import sys

VERSION = "0.3.6-beta.2"
ANDROID_VERSION = "0.3.6-beta.2"
if sys.platform == "android" or hasattr(sys, "getandroidapilevel"):
    VERSION = ANDROID_VERSION
REPOSITORY = "rayyu999/Foldmail"
