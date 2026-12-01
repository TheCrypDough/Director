# Build on each target OS: python -m PyInstaller --noconfirm Director.spec
from pathlib import Path
import sys
from PyInstaller.utils.hooks import copy_metadata

root = Path(SPECPATH)
datas = [(str(root / "static"), "static"),
         (str(root / "director" / "seeds"), "director/seeds"),
         (str(root / "skills"), "skills"),
         (str(root / "docs"), "docs"),
         (str(root / "LICENSE"), ".")]
datas += copy_metadata("certifi") + copy_metadata("pyinstaller")
for license_candidate in (Path(sys.base_prefix) / "LICENSE.txt", Path(sys.base_prefix) / "LICENSE"):
    if license_candidate.is_file():
        datas.append((str(license_candidate), "third-party/python"))
        break
a = Analysis([str(root / "desktop_launcher.py")], pathex=[str(root)],
             binaries=[], datas=datas, hiddenimports=[],
             hookspath=[], hooksconfig={}, runtime_hooks=[],
             excludes=["imageio_ffmpeg", "pytest", "unittest"], noarchive=False)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="Director",
          debug=False, bootloader_ignore_signals=False, strip=False, upx=False,
          console=False, disable_windowed_traceback=False,
          argv_emulation=False, target_arch=None, codesign_identity=None, entitlements_file=None)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="Director")
if sys.platform == "darwin":
    app = BUNDLE(coll, name="Director.app", icon=None,
                 bundle_identifier="org.director.local", version="0.1.0",
                 info_plist={"NSHighResolutionCapable": True})
