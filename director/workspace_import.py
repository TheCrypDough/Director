"""Import a desktop-selected frame collection into the running private workspace."""
import filecmp
import hashlib
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from .film_collections import _install

MAX_ARCHIVE = 1024 ** 3
CHUNK = 1024 * 1024


def import_workspace_collection(catalog, selected):
    source = Path(selected)
    if source.suffix.lower() != ".zip" or not source.is_file():
        raise ValueError("Choose a Director film collection ZIP containing shots.json and the reviewed images.")
    if not 0 < source.stat().st_size <= MAX_ARCHIVE:
        raise ValueError("Choose a collection ZIP up to 1 GiB.")
    directory = catalog.data_dir / "collections"
    directory.mkdir(exist_ok=True)
    # A ZIP already in this workspace keeps its existing collection identity.
    if source.resolve().parent == directory.resolve() and source.suffix == ".zip":
        return _install(catalog, source, "workspace")
    with TemporaryDirectory(prefix=".import-", dir=directory) as scratch:
        staged = Path(scratch) / "selected"
        digest = hashlib.sha256()
        total = 0
        with source.open("rb") as reader, staged.open("xb") as writer:
            while chunk := reader.read(CHUNK):
                total += len(chunk)
                if total > MAX_ARCHIVE:
                    raise ValueError("Choose a collection ZIP up to 1 GiB.")
                digest.update(chunk)
                writer.write(chunk)
        dest = directory / ("frames-" + digest.hexdigest() + ".zip")
        with catalog._lock:
            created = False
            try:
                if dest.exists():
                    if not dest.is_file() or not filecmp.cmp(staged, dest, shallow=False):
                        raise ValueError("A different file already occupies this collection name.")
                else:
                    # Publish complete bytes exclusively, even when another process creates the destination.
                    if os.name == "nt":
                        os.rename(staged, dest)
                    else:
                        os.link(staged, dest)
                    created = True
                return _install(catalog, dest, "workspace")
            except BaseException:
                if created:
                    dest.unlink(missing_ok=True)
                raise
