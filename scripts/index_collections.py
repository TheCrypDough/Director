"""Publish checksums for the public film packs tracked alongside this index."""
import hashlib
import json
from pathlib import Path
import zipfile


def main():
    directory = Path(__file__).resolve().parents[1] / "director" / "collections"
    entries = []
    for path in sorted(directory.glob("*.zip")):
        with path.open("rb") as source:
            archive_hash = hashlib.file_digest(source, "sha256").hexdigest()
        with zipfile.ZipFile(path) as pack:
            manifest = pack.read("shots.json")
        entries.append({"file": path.name, "shots": len(json.loads(manifest)),
                        "sha256": archive_hash, "manifest_sha256": hashlib.sha256(manifest).hexdigest()})
    (directory / "index.json").write_text(json.dumps({"version": 1, "collections": entries}, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
