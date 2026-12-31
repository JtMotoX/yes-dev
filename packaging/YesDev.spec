# PyInstaller recipe for YesDev.app. Run it through packaging/build_macos.py.
import os
import sys
from pathlib import Path

ROOT = Path(SPECPATH).parent
sys.path.insert(0, str(ROOT))
from mac_app import HELPERS

a = Analysis([str(ROOT / "mac_app.py")], pathex=[str(ROOT)],
             hiddenimports=["yes_dev_mac", "settings_mac", "cdp_multiplex", "ServiceManagement", *HELPERS],
             excludes=["pystray"])
exe = EXE(PYZ(a.pure), a.scripts, exclude_binaries=True, name="YesDev", console=False)
app = BUNDLE(
    COLLECT(exe, a.binaries, a.datas, name="YesDev"),
    name="YesDev.app", icon=os.environ["YESDEV_ICON"], bundle_identifier="com.jtmotox.yesdev",
    version=os.environ["YESDEV_VERSION"],
    info_plist={
        "CFBundleDisplayName": "YesDev",
        "CFBundleVersion": os.environ["YESDEV_BUILD"],
        "YesDevCommit": os.environ["YESDEV_COMMIT"],
        "LSUIElement": True,                     # in the Dock only when sync_dock says so
        "LSMinimumSystemVersion": "13.0",        # SMAppService
        "NSHighResolutionCapable": True,
    })
