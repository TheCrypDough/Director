"""Build a local Director collection from reviewed stills and optional REA evidence."""
import argparse
import filecmp
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from director.catalog import FIELDS, MAX_IMAGE, https_address, image_extension, with_framing


def local_file(folder, name):
    if not isinstance(name, str) or not re.fullmatch(r"[\w. -]+", name) or name in {".", ".."}:
        raise ValueError("Use filenames beside the manifest for local assets and evidence.")
    path = (folder / name).resolve(strict=True)
    if path.parent != folder or not path.is_file():
        raise ValueError("A bundle file points outside the manifest folder.")
    return path


def read_json(path, limit):
    if path.stat().st_size > limit:
        raise ValueError(f"{path.name} exceeds the JSON size limit.")
    return json.loads(path.read_text(encoding="utf-8-sig"))


def observed_images(path):
    evidence = read_json(path, 16 * 1024 * 1024)
    if not isinstance(evidence, dict) or not isinstance(evidence.get("records"), list):
        raise ValueError("Expected a complete REA JSON evidence bundle.")
    observations = {}
    for record in evidence["records"]:
        if not isinstance(record, dict) or record.get("operation") != "inspect_web_page":
            continue
        if record.get("predicate_type") != "rea.web-page-inspection":
            continue
        evidence_id = record.get("evidence_id", "")
        if not isinstance(evidence_id, str) or not re.fullmatch(r"ev_[a-f0-9]{64}", evidence_id):
            continue
        result = record["normalized_result"]
        nodes = {node["index"] for node in result["dom"]["nodes"] if node["node_name"] == "IMG"}
        for ref in result["metadata"]["dom_urls"]:
            if ref["attribute"] == "src" and ref["node_index"] in nodes and ref["destination_scope"] == "approved":
                observations[ref["url"]] = evidence_id
    return observations


def make_collection(manifest, output):
    manifest = Path(manifest).resolve(strict=True)
    output = Path(output)
    if output.suffix.lower() != ".zip":
        raise ValueError("Use a .zip filename for the collection.")
    data = read_json(manifest, 4 * 1024 * 1024)
    if not isinstance(data, dict) or data.get("format") not in ("rea", "local-export"):
        raise ValueError("Set format to rea or local-export.")
    if not isinstance(data.get("shots"), list) or not 1 <= len(data["shots"]) <= 2000:
        raise ValueError("Provide between 1 and 2,000 reviewed shots.")
    output.parent.mkdir(parents=True, exist_ok=True)
    evidence_cache, shots, seen, origins = {}, [], set(), set()
    bytes_total = 0
    with tempfile.TemporaryDirectory(dir=output.parent) as temp:
        stage = Path(temp) / "collection.zip"
        with zipfile.ZipFile(stage, "w") as pack:
            for row in data["shots"]:
                required = ("file", "sha256", "film", "title", "shot_size", "source_name", "source_url", "license", "attribution")
                if not isinstance(row, dict) or any(not isinstance(row.get(k), str) or not row[k].strip() for k in required):
                    raise ValueError("Each shot needs an image, digest, film, title, framing, credit, source and license.")
                https_address(row["source_url"])
                if row.get("license_url"):
                    https_address(row["license_url"])
                member = local_file(manifest.parent, row["file"])
                size = member.stat().st_size
                bytes_total += size
                if not 0 < size <= MAX_IMAGE or bytes_total > 256 * 1024 * 1024:
                    raise ValueError("A frame or collection exceeds its size limit.")
                image = member.read_bytes()
                extension = image_extension(image)
                if member.suffix.lower().replace(".jpeg", ".jpg") != extension:
                    raise ValueError(f"Image signature and filename disagree for {member.name}.")
                digest = hashlib.sha256(image).hexdigest()
                if digest != row["sha256"] or digest in seen:
                    raise ValueError(f"Duplicate image or incorrect SHA-256 for {member.name}.")
                seen.add(digest)
                origin = row.get("origin") or "urn:sha256:" + digest
                if "origin" in row:
                    https_address(origin)
                if origin in origins:
                    raise ValueError(f"Each still needs its own frame origin: {member.name}.")
                origins.add(origin)
                fields = FIELDS + ("title", "source_name", "source_url", "license", "license_url", "attribution",
                                   "description", "tags", "colors", "featured_rank")
                shot = {k: row[k] for k in fields if k in row}
                if any(not isinstance(v, str) for k, v in shot.items() if k not in ("tags", "colors", "featured_rank")):
                    raise ValueError("Shot metadata must be text.")
                for key in ("tags", "colors"):
                    if key in shot and (not isinstance(shot[key], list) or not all(isinstance(v,str) for v in shot[key])):
                        raise ValueError(f"{key} must be a list of text values.")
                rank = shot.setdefault("featured_rank", len(shots) + 1)
                if type(rank) is not int or rank < 1:
                    raise ValueError("featured_rank must be a positive integer.")
                source = "Reviewed local export. Film source and framing supplied by the importer."
                if data["format"] == "rea":
                    path = local_file(manifest.parent, row.get("evidence_file"))
                    if path not in evidence_cache:
                        evidence_cache[path] = observed_images(path)
                    observed = row.get("observed_url")
                    if not isinstance(observed, str) or observed not in evidence_cache[path]:
                        raise ValueError(f"REA did not record this approved IMG src for {member.name}.")
                    source = "REA observed image URL in " + evidence_cache[path][observed] + ". Framing from visual review."
                shot.update(sha256=digest, seed_file=digest[:24]+extension, origin=origin, metadata_origin=source)
                shot["title"] = with_framing(dict(shot))["title"]
                shots.append(shot)
                pack.writestr(zipfile.ZipInfo(shot["seed_file"]), image)
            pack.writestr(zipfile.ZipInfo("shots.json"), json.dumps(shots, ensure_ascii=False, indent=2).encode("utf-8"))
        if output.exists():
            if not output.is_file() or not filecmp.cmp(output, stage, shallow=False):
                raise FileExistsError(f"{output.name} already exists with different content. Choose a new filename.")
        else:
            os.link(stage, output)
    return len(shots)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("output", type=Path, help="Path to a .zip in the Director workspace collections folder")
    args = parser.parse_args()
    try:
        count = make_collection(args.manifest, args.output)
    except (OSError, ValueError, TypeError, KeyError) as error:
        parser.exit(1, str(error) + "\n")
    print(f"{count} shots · {args.output}")


if __name__ == "__main__":
    main()
