"""Local studio lifecycle and transport. No project data leaves this machine."""
from datetime import datetime
from contextlib import closing
import hashlib
import http.client
import json
import os
from pathlib import Path
import queue
import re
import secrets
import shutil
import sqlite3
import subprocess
import threading
import uuid
from urllib.parse import urlencode

from .gamebrain import Exchange, FPS, MAX_FRAMES


TOOLS = Path(__file__).resolve().parent.parent / "tools"
RENDER_JOB_ID = re.compile(r"[a-f0-9]{32}")
MAX_MATCHING_RENDERS = 5
MAX_RENDER_MANIFESTS = 40
MAX_RENDER_FRAMES = FPS * 10 * 60
MAX_RENDER_BYTES = 512 * 1024 * 1024
MAX_RENDER_MANIFEST_BYTES = 4 * 1024 * 1024


class StudioProblem(Exception):
    def __init__(self, message, status=409, code="studio"):
        super().__init__(message)
        self.status = status
        self.code = code


class CombinedStudio:
    def __init__(self, studio, origin):
        self.studio = studio
        self.origin = origin
        self.exchange = Exchange(studio.root)
        self.folder = studio.root / "gamebrain"
        self.lock = threading.RLock()
        self.closed = False
        self.web = None
        self.port = None
        self.secret = None
        self.node = shutil.which("node")
        self.node_checked = False
        root = os.environ.get("DIRECTOR_GAMEBRAIN_ROOT", "")
        self.root = Path(root).resolve() if root and Path(root).is_absolute() else None

    def status(self):
        if not self.root:
            message = "Set DIRECTOR_GAMEBRAIN_ROOT to your trusted GameBrain checkout to connect the local studio."
        elif not self.node:
            message = "Install Node.js 24 or newer to start GameBrain."
        elif not all((self.root / "src" / name).is_file() for name in
                     ("studio-server.mjs", "studio-store.mjs", "storyboard-store.mjs")):
            message = "Choose a GameBrain source directory with Studio and storyboard support."
        else:
            message = ""
        if not message and not self.node_checked:
            try:
                version = subprocess.run([self.node, "--version"], capture_output=True, env=self._environment(),
                                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), timeout=5)
                self.node_checked = int(version.stdout.lstrip(b"v").split(b".")[0]) >= 24
            except (OSError, ValueError, subprocess.TimeoutExpired):
                pass
            if not self.node_checked:
                message = "Install Node.js 24 or newer and restart Director."
        return dict(available=not message, message=message, running=self.web is not None and self.web.poll() is None)

    @staticmethod
    def _environment():
        # Leave provider keys, Node startup flags and other studio settings behind.
        return {k: v for k, v in os.environ.items() if k.upper() in {
            "SYSTEMROOT", "WINDIR", "PATH", "PATHEXT", "COMSPEC", "TMP", "TEMP", "TMPDIR",
            "HOME", "USERPROFILE", "LANG", "LC_ALL", "LOCALAPPDATA", "APPDATA"}}

    def _options(self, script):
        current = self.status()
        if self.closed or not current["available"]:
            raise StudioProblem(current["message"] or "This workspace is closed.", 503)
        return dict(args=[self.node, str(TOOLS / script), str(self.root), str(self.folder)],
                    cwd=self.root, env=self._environment(), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))

    def _discard_interrupted_copy(self, version, movie):
        # The child has exited. Never infer ownership from the directory listing.
        # Only remove this attempt's new, uncommitted, byte-identical prefix.
        target = self.folder / "library" / version
        database = self.folder / "studio.sqlite"
        try:
            if (not target.is_file() or target.resolve() != target or database.resolve() != database
                    or target.stat().st_nlink != 1 or target.stat().st_size > MAX_RENDER_BYTES):
                return
            with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as db:
                if db.execute("SELECT 1 FROM library_version WHERE id=?", (version,)).fetchone():
                    return
            with target.open("rb") as copied, movie.open("rb") as source:
                identity = os.fstat(copied.fileno())
                while chunk := copied.read(1024 * 1024):
                    if source.read(len(chunk)) != chunk:
                        return
            if os.path.samestat(identity, target.lstat()):
                target.unlink()
        except (OSError, RuntimeError, sqlite3.Error):
            # Preserve uncertain material for recovery.
            return

    def _run(self, request):
        options = self._options("gamebrain-host.mjs")
        version = None
        if request["action"] == "pinRender":
            version = str(uuid.uuid4())
            if os.path.lexists(self.folder / "library" / version):
                raise StudioProblem("Could not reserve a new private Library version.")
            options["env"]["DIRECTOR_PIN_VERSION"] = version
        try:
            result = subprocess.run(**options, input=json.dumps(request, ensure_ascii=False).encode(),
                                    timeout=300 if version else 35)
            answer = json.loads(result.stdout)
        except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
            if version:
                self._discard_interrupted_copy(version, Path(request["mediaPath"]))
            raise StudioProblem("GameBrain did not respond. Check Node.js 24 and the GameBrain dependencies, then refresh before retrying.", 503) from exc
        if not answer.get("ok") or result.returncode:
            raise StudioProblem(answer.get("error") or "GameBrain could not open this project.",
                                code=answer.get("code", "studio"))
        return answer

    def _start(self):
        if self.web is not None and self.web.poll() is None:
            return
        self._stop()
        self._run({"action": "init"})
        opts = self._options("gamebrain-studio.mjs")
        opts["args"].append(self.origin)
        self.secret = secrets.token_urlsafe(36)
        try:
            self.web = subprocess.Popen(**opts, stdin=subprocess.PIPE)
            self.web.stdin.write(self.secret.encode() + b"\n")
            self.web.stdin.flush()
            ready = queue.Queue(1)
            def listen(stream):
                with stream:
                    ready.put(stream.readline(80))
                    while stream.read(4096):
                        pass
            threading.Thread(target=listen, args=(self.web.stdout,), daemon=True).start()
            self.port = int(ready.get(timeout=25))
            if not 1 <= self.port <= 65535:
                raise ValueError
        except (OSError, ValueError, queue.Empty) as exc:
            self._stop()
            raise StudioProblem("GameBrain could not start. Check the checkout, Node version and installed packages.", 503) from exc

    def launch(self):
        """Obtain a one-use entry link. The browser never sees the workspace key."""
        with self.lock:
            if self.closed:
                raise StudioProblem("Studio closed.")
            self._start()
            host = f"http://127.0.0.1:{self.port}"
            connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=8)
            try:
                connection.request("POST", "/studio/sign-in",
                                   urlencode(dict(key=self.secret, device="Director local studio")),
                                   {"Content-Type": "application/x-www-form-urlencoded", "Origin": host})
                response = connection.getresponse()
                entry = response.getheader("X-Director-Entry", "")
                if response.status != 303 or not re.fullmatch(
                    rf"http://d-[a-f0-9]{{32}}\.localhost:{self.port}/entry/[a-f0-9]{{64}}", entry
                ):
                    raise StudioProblem("GameBrain could not create a private Studio session.")
                return {"url": entry}
            except (OSError, http.client.HTTPException) as exc:
                raise StudioProblem("GameBrain closed before sign-in finished. Try again.", 503) from exc
            finally:
                connection.close()

    def _stop(self):
        if self.web:
            try:
                self.web.stdin.close()
            except OSError:
                pass
            try:
                self.web.wait(timeout=4)
            except subprocess.TimeoutExpired:
                self.web.kill()
                self.web.wait(timeout=4)
        self.web = self.secret = self.port = None

    def close(self):
        with self.lock:
            self.closed = True
            self._stop()

    def _render_candidate(self, job, board_id, snapshot):
        """Return the safe description and private file details for a frozen edit."""
        ident = job.get("id")
        created = job.get("created_at")
        if (not isinstance(ident, str) or not RENDER_JOB_ID.fullmatch(ident)
                or job.get("kind") != "local-film" or job.get("status") != "completed"
                or job.get("board_id") != board_id or not isinstance(created, str)):
            return None
        try:
            if datetime.fromisoformat(created).tzinfo is None:
                return None
        except ValueError:
            return None
        result = job.get("result")
        movie_url, manifest_url = f"/exports/{ident}.mp4", f"/exports/{ident}.json"
        if not isinstance(result, dict) or result.get("url") != movie_url or result.get("manifest_url") != manifest_url:
            return None
        # Resolve the artifact by its job ID. Even an in-workspace alias is not
        # the completed job's canonical export, and no caller supplies a path.
        exports = self.studio.root / "exports"
        try:
            movie = self.studio.file(movie_url)
            manifest_path = self.studio.file(manifest_url)
            if (movie != exports / f"{ident}.mp4" or manifest_path != exports / f"{ident}.json"
                    or not 0 < movie.stat().st_size <= MAX_RENDER_BYTES):
                return None
            with manifest_path.open("rb") as stream:
                raw = stream.read(MAX_RENDER_MANIFEST_BYTES + 1)
            if len(raw) > MAX_RENDER_MANIFEST_BYTES:
                return None
            manifest = json.loads(raw)
        except (OSError, ValueError, RuntimeError):
            return None
        if not isinstance(manifest, dict) or manifest.get("fps") != FPS or result.get("fps") != FPS:
            return None
        source = manifest.get("board")
        if (not isinstance(source, dict) or source.get("id") != board_id
                or type(source.get("revision")) is not int or source["revision"] != snapshot["board_revision"]
                or not isinstance(source.get("frames"), list)
                or any(not isinstance(frame, dict) for frame in source["frames"])):
            return None
        frames = [frame for frame in source["frames"] if frame.get("type") != "note"]
        if [frame.get("id") for frame in frames] != snapshot["frame_ids"]:
            return None
        counts = []
        for frame in frames:
            duration = frame.get("duration")
            if type(duration) not in (int, float) or not 1 / FPS <= duration <= MAX_FRAMES / FPS:
                return None
            counts.append(round(duration * FPS))
        if counts != [placement["frames"] for placement in snapshot["packet"]["placements"]]:
            return None
        total = sum(counts)
        if (not 0 < total <= MAX_RENDER_FRAMES or manifest.get("video_frames") != total
                or result.get("video_frames") != total or manifest.get("duration") != total / FPS
                or result.get("duration") != total / FPS or any(count < 3 for count in counts)):
            return None
        digest, width, height = (manifest.get(field) for field in ("sha256", "width", "height"))
        if (not isinstance(digest, str) or not re.fullmatch(r"[a-f0-9]{64}", digest)
                or any(type(size) is not int or not 0 < size <= 1920 for size in (width, height))
                or (width, height) != (result.get("width"), result.get("height"))):
            return None
        horizontal, vertical = (int(part) for part in snapshot["packet"]["format"].split(":"))
        if width * vertical != height * horizontal:
            return None
        return {"id": ident, "width": width, "height": height, "frames": total, "created": created}, movie, digest

    def _matching_renders(self, board_id, snapshot):
        candidates = []
        inspected = 0
        for job in reversed(self.studio.state["jobs"]):
            if job.get("kind") != "local-film" or job.get("board_id") != board_id or job.get("status") != "completed":
                continue
            inspected += 1
            candidate = self._render_candidate(job, board_id, snapshot)
            if candidate:
                candidates.append(candidate[0])
            if len(candidates) == MAX_MATCHING_RENDERS or inspected == MAX_RENDER_MANIFESTS:
                break
        return candidates

    def _pin_render(self, board_id, snapshot, params):
        if (params.keys() != {"sha256", "render", "expectedVersion", "confirmed"}
                or not isinstance(params["render"], str) or not RENDER_JOB_ID.fullmatch(params["render"])
                or type(params["expectedVersion"]) is not int or not 1 <= params["expectedVersion"] < 2**53
                or params["confirmed"] is not True):
            raise ValueError("Confirm the matching Director render and the current GameBrain storyboard version.")
        with self.studio.lock:
            if not self.studio.handle("GET", "/api/studio/boards/" + board_id)["active"]:
                raise StudioProblem("Restore this project before making a production handoff.")
            job = next((job for job in reversed(self.studio.state["jobs"]) if job.get("id") == params["render"]), None)
            candidate = self._render_candidate(job, board_id, snapshot) if job else None
            if candidate is None:
                raise StudioProblem("Choose a completed Director render that matches the frozen edit.")
            _, movie, expected_digest = candidate
            try:
                with movie.open("rb") as stream:
                    actual_digest = hashlib.file_digest(stream, "sha256").hexdigest()
            except OSError as error:
                raise StudioProblem("The Director render can no longer be read.") from error
            if actual_digest != expected_digest:
                raise StudioProblem("The Director render no longer matches its saved digest. Render the frozen edit again.")
            return self._run(dict(action="pinRender", snapshot=snapshot["content"], expectedVersion=params["expectedVersion"],
                                  mediaPath=str(movie), mediaSha256=actual_digest))

    def handle(self, method, path, params):
        if method == "GET" and path == "/api/gamebrain/status":
            return self.status()
        source = re.fullmatch(r"/api/gamebrain/source/([a-f0-9]{64})", path)
        if method == "GET" and source:
            return {"id": self.exchange.source_board(source[1])}
        match = re.fullmatch(r"/api/gamebrain/([0-9a-f]{32})/(freeze|history|receive|publish|check|review|pin-render)", path)
        if not match or method != ("GET" if match[2] == "history" else "POST"):
            raise StudioProblem("Unknown studio action.", 404)
        ident, action = match.groups()
        with self.studio.lock:
            data = self.studio.handle("GET", "/api/studio/boards/" + ident)
            if not data["active"]:
                raise StudioProblem("Restore this project before opening its production history.")
            board = data["board"]
            if action == "freeze":
                return self.exchange.freeze(board, params)
            if action == "receive":
                return self.exchange.receive(board, params)
        history = self.exchange.history(board)
        if action == "history":
            return history
        snapshot = next((s for s in history["snapshots"] if s["sha256"] == params.get("sha256")), None)
        if snapshot is None:
            raise StudioProblem("Select a saved cut from this project.", 404)
        if action == "pin-render":
            with self.lock:
                return self._pin_render(ident, snapshot, params)
        permitted = {"check": set(), "publish": {"expectedVersion", "projectKind"},
                     "review": {"receipt", "placement", "shot", "offset", "text", "note"}}[action]
        if params.keys() - permitted - {"sha256"}:
            raise ValueError("Unexpected GameBrain field.")
        if action == "review":
            self.exchange.validate_review_draft(params)
        request = {k: params[k] for k in permitted if k in params}
        request.update(action={"publish": "import", "check": "status", "review": "review"}[action],
                       snapshot=snapshot["content"])
        with self.lock:
            response = self._run(request)
            if action == "check" and response.get("status") == "imported":
                # A close between the GameBrain transaction and Director's receipt
                # must not discard a confirmed review. Recover one bounded page.
                digest = snapshot["sha256"]
                cursor, previous_rejections = self.exchange.review_recovery(board, digest)
                pending = self._run(dict(action="pending", snapshot=snapshot["content"], after=cursor))
                recovered = rejected = 0
                for note in pending["notes"]:
                    if (not isinstance(note, dict) or note.get("sha256") != digest
                            or any(note.get(k) != v for k, v in response["receipt"].items())):
                        rejected += 1
                        continue
                    try:
                        result = self.exchange.receive(board, note)
                    except ValueError:
                        # Keep incompatible legacy receipts in GameBrain. A bad
                        # receipt cannot keep later reviews from reaching Director.
                        rejected += 1
                    else:
                        recovered += not result["duplicate"]
                after = pending["after"]
                if after != cursor or rejected:
                    self.exchange.save_review_recovery(board, digest, after, previous_rejections + rejected)
                response["recovered"] = recovered
                response["reviewRecovery"] = {"rejected": previous_rejections + rejected, "more": pending["more"]}
            if action in ("check", "publish") and response.get("status") == "imported":
                with self.studio.lock:
                    response["matchingRenders"] = self._matching_renders(ident, snapshot)
            if action == "review":
                response.update(self.exchange.receive(board, response["note"]))
            return response
