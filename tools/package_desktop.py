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
    for entry in root.rglob("*"):
        if entry.name in ("userdata", "studio.json", "sharing.json", "desktop.lock") or entry.name.endswith((".sqlite3", ".sqlite3-wal", ".sqlite3-shm", ".sqlite3-journal")):
            raise SystemExit("Personal runtime data was found inside the app. Refusing to package it.")
        if entry.parts[-2:] in {("director", "seeds"), ("director", "collections"), ("docs", "screenshots")}:
            raise SystemExit("A legacy catalog or sample assets were found inside the app. Rebuild Director.spec before packaging.")
        if entry.is_symlink() and not entry.resolve().is_relative_to(root):
            raise SystemExit("A bundle symlink points outside the app. Refusing to package it.")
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
    with archive.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    checksum = archive.with_name(archive.name + ".sha256")
    checksum.write_text(digest + "  " + archive.name + "\n", encoding="ascii")
    print(str(archive) + " (" + str(archive.stat().st_size) + " bytes)")


if __name__ == "__main__":
    main()
