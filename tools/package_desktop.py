"""Archive only a verified native build; never copy personal runtime data."""
import argparse
import hashlib
import platform
from pathlib import Path
import subprocess
import sys
import tarfile
import zipfile


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dist", type=Path, default=Path("dist"))
    options = parser.parse_args()
    dist = options.dist.resolve()
    arch = {"AMD64": "x64", "x86_64": "x64", "aarch64": "arm64"}.get(platform.machine(), platform.machine().lower())
    operating_system = {"win32": "windows", "darwin": "macos"}.get(sys.platform, "linux")
    stem = "Director-" + operating_system + "-" + arch
    root = dist / ("Director.app" if sys.platform == "darwin" else "Director")
    if not root.is_dir():
        raise SystemExit("Build Director.spec first; application directory is missing.")
    if any(p.name in ("userdata", "catalog.sqlite3", "desktop.lock") for p in root.rglob("*")):
        raise SystemExit("Personal runtime data was found inside the app. Refusing to package it.")
    if sys.platform == "darwin":
        archive = dist / (stem + ".zip")
        subprocess.run(["ditto", "-c", "-k", "--sequesterRsrc", "--keepParent", str(root), str(archive)], check=True)
    elif sys.platform == "win32":
        archive = dist / (stem + ".zip")
        with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as bundle:
            for path in sorted(root.rglob("*")):
                if path.is_file():
                    bundle.write(path, path.relative_to(dist))
    else:
        archive = dist / (stem + ".tar.gz")
        with tarfile.open(archive, "w:gz") as bundle:
            bundle.add(root, arcname=root.name)
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    checksum = archive.with_name(archive.name + ".sha256")
    checksum.write_text(digest + "  " + archive.name + "\n", encoding="ascii")
    print(str(archive) + " (" + str(archive.stat().st_size) + " bytes)")


if __name__ == "__main__":
    main()
