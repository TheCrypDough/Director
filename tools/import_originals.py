"""Verify and import a local manifest of ImageGen stills into Director originals."""

import argparse
import base64
import hashlib
from http.client import HTTPConnection, HTTPException
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from director.catalog import DIRECTOR_ORIGINAL, FIELDS, LIST_FIELDS, MAX_IMAGE, clean, image_extension


MAX_MANIFEST = 2 * 1024 * 1024
MAX_ROWS = 1000
REQUIRED_LABELS = ("title", "film", "shot_size")
TEXT_LABELS = FIELDS + ("title", "description")


def read_bounded(path, limit):
    if path.drive.startswith("\\\\") or not path.is_file():
        raise ValueError(f"Choose a local file for {path.name}.")
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError(f"{path.name} exceeds the {limit // (1024 * 1024)} MiB limit.")
    return data


def load_manifest(manifest):
    rows = json.loads(read_bounded(manifest, MAX_MANIFEST).decode("utf-8-sig"))
    if not isinstance(rows, list) or not 1 <= len(rows) <= MAX_ROWS:
        raise ValueError(f"The manifest must be an array of 1 to {MAX_ROWS:,} shots.")
    prepared = []
    seen = set()
    for index, row in enumerate(rows, start=1):
        if not isinstance(row, dict) or not isinstance(row.get("path"), str) or not row["path"].strip():
            raise ValueError(f"Shot {index} needs a path to its local image.")
        path = manifest.parent / Path(row["path"])
        labels = {key: row[key] for key in TEXT_LABELS + LIST_FIELDS if key in row}
        expected_labels = {}
        for key, value in labels.items():
            if key in LIST_FIELDS:
                if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
                    raise ValueError(f"Shot {index} needs an array of strings for {key}.")
                expected_labels[key] = list(dict.fromkeys(clean(item, 80) for item in value if clean(item, 80)))[:40]
            else:
                if not isinstance(value, str):
                    raise ValueError(f"Shot {index} needs text for {key}.")
                expected_labels[key] = clean(value, 4000 if key == "description" else 300)
        if any(not expected_labels.get(key) for key in REQUIRED_LABELS):
            raise ValueError(f"Shot {index} needs a title, fictional film and shot_size.")
        data = read_bounded(path, MAX_IMAGE)
        image_extension(data)
        digest = hashlib.sha256(data).hexdigest()
        if "sha256" in row and row["sha256"] != digest:
            raise ValueError(f"SHA-256 differs from the manifest for shot {index} ({path.name}).")
        if digest in seen:
            raise ValueError(f"Shot {index} duplicates an earlier image in this manifest.")
        seen.add(digest)
        prepared.append((path, labels, expected_labels, digest))
    return prepared


def local_origin(value):
    match = re.fullmatch(r"http://127\.0\.0\.1:([1-9][0-9]{0,4})/?", value)
    if not match or int(match[1]) > 65535:
        raise argparse.ArgumentTypeError("Use the Director URL at http://127.0.0.1:PORT.")
    return value.rstrip("/")


def request(origin, path, *, payload=None, token=None, limit=64 * 1024):
    # HTTPConnection uses the explicit loopback host with no proxy or redirect handling.
    connection = HTTPConnection("127.0.0.1", int(origin.rsplit(":", 1)[1]), timeout=30)
    try:
        if payload is None:
            connection.request("GET", path)
        else:
            connection.request("POST", path, json.dumps(payload).encode("utf-8"), {
                "Content-Type": "application/json", "Origin": origin, "X-Director-Token": token,
            })
        with connection.getresponse() as response:
            if response.status != (200 if payload is None else 201):
                raise ValueError(f"Director returned HTTP {response.status} for {path}.")
            body = response.read(limit + 1)
            if len(body) > limit:
                raise ValueError(f"Director returned an oversized response for {path}.")
            return body
    finally:
        connection.close()


def import_originals(origin, shots):
    session = json.loads(request(origin, "/api/session"))
    token = session.get("token") if isinstance(session, dict) else None
    if not isinstance(token, str) or not token:
        raise ValueError("The Director session token was unavailable.")
    verified = []
    for path, labels, expected_labels, digest in shots:
        try:
            data = read_bounded(path, MAX_IMAGE)
            if hashlib.sha256(data).hexdigest() != digest:
                raise ValueError("The image changed after manifest validation.")
            payload = dict(labels, provenance_kind=DIRECTOR_ORIGINAL,
                           attribution="Director original generated with OpenAI ImageGen.",
                           license="Private workspace reference", image_base64=base64.b64encode(data).decode("ascii"))
            saved = json.loads(request(origin, "/api/shots", payload=payload, token=token))
            if not isinstance(saved, dict) or saved.get("provenance_kind") != DIRECTOR_ORIGINAL:
                raise ValueError("Director did not return an original. The bytes may already have other provenance.")
            sid = saved.get("id")
            if not isinstance(sid, str) or not re.fullmatch(r"shot-[0-9a-f]{20}", sid) or saved.get("image_url") != f"/media/{sid}":
                raise ValueError("Director did not return a valid local media identity.")
            if any(saved.get(key) != value for key, value in expected_labels.items()):
                raise ValueError(f"Saved labels differ from the manifest for {sid}. Existing labels were preserved.")
            stored = request(origin, f"/media/{sid}", limit=MAX_IMAGE)
            if hashlib.sha256(stored).hexdigest() != digest:
                raise ValueError("The stored image does not match the input SHA-256.")
            verified.append(dict(id=sid, title=saved["title"], sha256=digest))
        except (OSError, HTTPException, ValueError) as error:
            raise ValueError(f"Verified {len(verified)} of {len(shots)} shots before {path.name}: {error}") from error
    return {"verified": len(verified), "shots": verified}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path, help="JSON array with path, title, film, shot_size and optional labels or sha256")
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--origin", type=local_origin, help="loopback URL of the running Director workspace")
    action.add_argument("--check", action="store_true", help="validate files and print hashes without importing")
    args = parser.parse_args()
    try:
        shots = load_manifest(args.manifest)
        if args.check:
            result = {"checked": len(shots), "shots": [dict(title=labels["title"], sha256=digest)
                                                       for _, _, labels, digest in shots]}
        else:
            result = import_originals(args.origin, shots)
    except (OSError, HTTPException, ValueError, RecursionError) as error:
        parser.exit(1, f"{error}\n")
    print(json.dumps(result))


if __name__ == "__main__":
    main()
