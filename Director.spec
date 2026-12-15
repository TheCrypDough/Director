# Build on each target OS: python -m PyInstaller --noconfirm Director.spec
from pathlib import Path
import re
from runpy import run_path
import shutil
import subprocess
import sys
import sysconfig
from PyInstaller.config import CONF
from PyInstaller.utils.hooks import collect_dynamic_libs, copy_metadata, get_package_paths

root = Path(SPECPATH)
datas = [(str(root / "static"), "static"),
         (str(root / "tools" / "gamebrain-host.mjs"), "tools"),
         (str(root / "tools" / "gamebrain-studio.mjs"), "tools"),
         (str(root / "skills"), "skills"),
         (str(root / "LICENSE"), ".")]
datas += [(str(document), "docs") for document in sorted((root / "docs").glob("*.md"))]
datas += [(str(root / "licenses" / component), "third-party/" + component)
          for component in ("clip", "libmpdec", "openssl", "tcl", "tk", "tokenizers")]
for distribution in ("certifi", "pyinstaller", "numpy", "Pillow", "onnxruntime", "tokenizers"):
    datas += copy_metadata(distribution)
onnxruntime = Path(get_package_paths("onnxruntime")[1])
datas += [(str(onnxruntime / name), "third-party/onnxruntime")
          for name in ("LICENSE", "ThirdPartyNotices.txt")]
# The standard hook collects unversioned provider libraries. Keep versioned
# Linux SONAMEs beside them without collecting the wheel's model samples.
binaries = collect_dynamic_libs("onnxruntime", search_patterns=["lib*.so.*"])
license_dirs = [Path(sys.base_prefix), Path(sysconfig.get_path("stdlib"))]
python_license = next((folder / name for folder in license_dirs for name in ("LICENSE.txt", "LICENSE") if (folder / name).is_file()), None)
if python_license is None:
    raise SystemExit("Build from a Python distribution that includes its CPython LICENSE or LICENSE.txt.")
datas.append((str(python_license), "third-party/python"))
a = Analysis([str(root / "desktop_launcher.py")], pathex=[str(root)],
             binaries=binaries, datas=datas, hiddenimports=[],
             hookspath=[], hooksconfig={}, runtime_hooks=[],
             excludes=["imageio_ffmpeg", "pytest", "unittest"], noarchive=False)

# Ubuntu's Tcl/Tk dependencies are collected from the OS by PyInstaller.
# Keep the notices from those exact installed packages and their source versions.
if sys.platform == "linux" and (dpkg := shutil.which("dpkg-query")):
    system_libraries = set()
    for _, source, kind in a.binaries:
        if kind == "BINARY":
            library = Path(source).resolve()
            if library.is_relative_to("/usr/lib") or library.is_relative_to("/lib"):
                system_libraries.add(library.name)
    if system_libraries:
        ownership = subprocess.run([dpkg, "--search", *("*/" + name for name in sorted(system_libraries))],
                                   capture_output=True, text=True).stdout
        # dpkg-query also prints diversion notices, whose prefixes are not package names.
        packages = sorted({package for line in ownership.splitlines() if ": " in line
                           for package in line.split(": ", 1)[0].split(", ")
                           if re.fullmatch(r"[a-z0-9][a-z0-9+.-]*(?::[a-z0-9-]+)?", package)})
        if packages:
            fields = "${binary:Package}\t${Version}\t${source:Package}\t${source:Version}\n"
            versions = subprocess.check_output([dpkg, "--show", "--showformat=" + fields, *packages], text=True)
            common = set()
            for row in versions.splitlines():
                package = row.split("\t", 1)[0].split(":", 1)[0]
                notice = Path("/usr/share/doc") / package / "copyright"
                if not notice.is_file():
                    raise SystemExit("Missing installed package copyright notice: " + str(notice))
                a.datas.append((f"third-party/linux/{package}/copyright", str(notice), "DATA"))
                common.update(re.findall(r"/usr/share/common-licenses/([\w.+-]+)",
                                         notice.read_text(encoding="utf-8", errors="replace")))
            for name in sorted(common):
                notice = Path("/usr/share/common-licenses") / name
                if notice.is_file():
                    a.datas.append((f"third-party/linux/common-licenses/{name}", str(notice), "DATA"))
            inventory = Path(CONF["workpath"]) / "linux-package-versions.tsv"
            inventory.write_text("binary_package\tversion\tsource_package\tsource_version\n" + versions, encoding="utf-8")
            a.datas.append(("third-party/linux/package-versions.tsv", str(inventory), "DATA"))

pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="Director",
          debug=False, bootloader_ignore_signals=False, strip=False, upx=False,
          console=False, disable_windowed_traceback=False,
          argv_emulation=False, target_arch=None, codesign_identity=None, entitlements_file=None)
executables = [exe]
if sys.platform in ("win32", "darwin"):
    # Keep the desktop bootloader windowed and give MCP its own console-capable entry point.
    executables.append(EXE(pyz, a.scripts, [], exclude_binaries=True, name="Director-MCP",
                           debug=False, strip=False, upx=False, console=True,
                           hide_console="hide-early" if sys.platform == "win32" else None))
coll = COLLECT(*executables, a.binaries, a.datas, strip=False, upx=False, name="Director")
if sys.platform == "darwin":
    app = BUNDLE(coll, name="Director.app", icon=None,
                 bundle_identifier="org.director.local", version=run_path(str(root / "director" / "__init__.py"))["__version__"],
                 info_plist={"NSHighResolutionCapable": True, "LSBackgroundOnly": False})
