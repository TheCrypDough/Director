# Build on each target OS: python -m PyInstaller --noconfirm Director.spec
from pathlib import Path
import sys
import sysconfig
from PyInstaller.utils.hooks import copy_metadata

root = Path(SPECPATH)
datas = [(str(root / "static"), "static"),
         (str(root / "director" / "seeds"), "director/seeds"),
         (str(root / "skills"), "skills"),
         (str(root / "docs"), "docs"),
         (str(root / "LICENSE"), ".")]
datas += copy_metadata("certifi") + copy_metadata("pyinstaller")
license_dirs = [Path(sys.base_prefix), Path(sysconfig.get_path("stdlib"))]
python_license = next((folder / name for folder in license_dirs for name in ("LICENSE.txt", "LICENSE") if (folder / name).is_file()), None)
if python_license is None:
    raise SystemExit("Build from a Python distribution that includes its CPython LICENSE or LICENSE.txt.")
datas.append((str(python_license), "third-party/python"))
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
