"""Entry point invoked by the bundled Mach-O launcher."""
import os
import sys
from pathlib import Path

resources = Path(os.environ["RESOURCEPATH"])
stdlib = resources / "lib" / "python3.12"
sys.path[:] = [str(path) for path in (resources, stdlib, stdlib / "lib-dynload", stdlib / "site-packages")]
sys.dont_write_bytecode = True
os.environ["SSL_CERT_FILE"] = str(stdlib / "site-packages" / "certifi" / "cacert.pem")

from desktop.main import run

run()
