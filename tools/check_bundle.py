"""Run the real frozen application without opening windows or using the network."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from director.catalog import Catalog


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dist", type=Path, default=Path("dist"))
    parser.add_argument("--output", type=Path, default=Path("frozen-smoke.json"))
    options = parser.parse_args()
    if sys.platform == "win32":
        executable = options.dist / "Director" / "Director.exe"
    elif sys.platform == "darwin":
        executable = options.dist / "Director.app" / "Contents" / "MacOS" / "Director"
    else:
        executable = options.dist / "Director" / "Director"
    output = options.output.resolve()
    subprocess.run([str(executable.resolve()), "--self-test-output", str(output)], check=True, timeout=45)
    result = json.loads(output.read_text(encoding="utf-8"))
    if result.get("status") != "ok" or result.get("frozen") is not True:
        raise SystemExit("Frozen app verification failed: " + str(result))
    with tempfile.TemporaryDirectory(prefix="director-bundle-sync-") as directory:
        workspace = Path(directory) / "scheduled workspace"
        catalog = Catalog(workspace)
        sources = catalog.source_status()["sources"]
        catalog.configure_sources({"sources": [{"id": source["id"], "enabled": False} for source in sources]})
        lease = workspace / "catalog-sync.lock"
        lease.unlink(missing_ok=True)
        subprocess.run([str(executable.resolve()), "--sync", "--data-dir", str(workspace)],
                       check=True, timeout=45, cwd=directory, env={**os.environ, "DIRECTOR_DATA_DIR": str(workspace)})
        shots = catalog.search({})["total"]
        if not lease.is_file() or shots != 24 or any(source["enabled"] for source in catalog.source_status()["sources"]):
            raise SystemExit("Frozen headless sync did not preserve the isolated disabled-source workspace")
        result["headless_sync"] = {"status": "ok", "shots": shots, "disabled_sources": len(sources)}
        # Use an existing bundled image only inside the disposable fixture workspace.
        seed = catalog.search({"page_size": 1})["shots"][0]
        original = catalog.media_path(seed["id"]).read_bytes()
        archive = workspace / "shotdeck-inbox" / "native-inbox-fixture.zip"
        with zipfile.ZipFile(archive, "w") as bundle:
            bundle.writestr("fixture.jpg", original)
        subprocess.run([str(executable.resolve()), "--sync", "--data-dir", str(workspace)],
                       check=True, timeout=45, cwd=directory)
        imported = catalog.search({"collection": "shotdeck"})
        if imported["total"] != 1 or catalog.media_path(imported["shots"][0]["id"]).read_bytes() != original:
            raise SystemExit("Frozen inbox import failed to preserve the original JPEG")
        result["inbox_fixture_import"] = "byte-identical"
    output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
