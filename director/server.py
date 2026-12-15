"""Serve one local Director workspace. All application data is kept under data_dir."""
import argparse
import hmac
import json
import mimetypes
import os
import re
import secrets
import sys
import threading
import time
import webbrowser
from functools import partial
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qsl, unquote, urlsplit

from . import __version__
from . import arrivals, deck_watch, shot_links
from .runtime import WorkspaceInUse, WorkspaceLock, default_data_dir
from .catalog import (COLLECTION_PROVENANCE, FACET_FIELDS, TITLE_FILTER_FIELDS, UNCLASSIFIED_MEDIA,
                      Catalog, media_type_metadata)
from .shotdeck import MAX_ARCHIVE, initialize_private_feed, private_feed, receive_deck, receive_reference_jpeg
from .shotdeck_notices import TuesdayDrops
from .drop_library import local_matches, sync_once
from .drop_previews import ArticlePreviews
from .chat import Conversations
from .combined import CombinedStudio, StudioProblem
from .cinematic import cinematic_kit
from .color_search import ColorSearch
from .desk import Desk
from .discover import discover
from .knowledge import Knowledge, RELEVANCE_PATH
from .live_review import LiveReview
from .clip_content import ClipContentSearch
from .semantic_model import SemanticModel
from .semantic_search import SemanticSearch
from .studio import HiggsfieldReconnectRequired, Studio
from .sharing import Sharing
from .title_details import TitleDetails
from .visual_search import VisualSearch

ROOT = Path(__file__).resolve().parent.parent
MAX_BODY = 48 * 1024 * 1024
SHOT_LINK_POST_LIMITS = {"/api/shotdeck/links": shot_links.MAX_BODY,
                         "/api/shotdeck/links/remove": shot_links.MAX_BODY,
                         "/api/shotdeck/links/attach": 4096}
COLOR_SEARCH_POST_LIMIT = 32 * 1024
FRAMING_SUGGESTIONS_PATH = "/api/framing-suggestions"


def unique_json_fields(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("Supply each JSON field once.")
    return fields


class LocalServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, port, data_dir, schedule=True):
        data_dir = Path(data_dir).resolve()
        self.workspace_lock = WorkspaceLock(data_dir)
        if not self.workspace_lock.acquire():
            raise WorkspaceInUse(self.workspace_lock.existing_url())
        try:
            super().__init__(("127.0.0.1", port), Handler)
            self.token = secrets.token_urlsafe(32)
            self.origin = f"http://127.0.0.1:{self.server_port}"
            self.catalog = Catalog(data_dir)
            initialize_private_feed(self.catalog)
            arrivals.initialize(self.catalog)
            shot_links.initialize(self.catalog)
            self.shotdeck_notices = TuesdayDrops(data_dir, refresh_enabled=schedule)
            self.article_previews = ArticlePreviews(self.shotdeck_notices)
            self.title_details = TitleDetails(self.catalog)
            self.studio = Studio(data_dir, self.catalog)
            self.combined = CombinedStudio(self.studio, self.origin)
            self.knowledge = Knowledge(data_dir)
            self.chats = Conversations(data_dir, self.studio, self.knowledge)
            self.desk = Desk(data_dir, self.catalog)
            self.studio.clip_path = self.desk.clip_path
            self.sharing = Sharing(data_dir, self.catalog, self.studio)
            self.live_review = LiveReview(self.studio, self.catalog)
            self.visual_search = VisualSearch(self.catalog)
            self.color_search = ColorSearch(self.catalog, self.desk.motion_availability)
            self.semantic_model = SemanticModel(data_dir)
            self.semantic_search = SemanticSearch(self.catalog, self.semantic_model, desk_db=self.desk.db)
            self.clip_content = ClipContentSearch(self.desk, self.semantic_search)
            if schedule:
                self.catalog.start_scheduler()
            self.workspace_lock.record(self.origin)
        except BaseException:
            if hasattr(self, "socket"):
                super().server_close()
            self.workspace_lock.release()
            raise

    def server_close(self):
        try:
            if hasattr(self, "combined"):
                self.combined.close()
            if hasattr(self, "shotdeck_notices"):
                self.shotdeck_notices.close()
            if hasattr(self, "studio"):
                self.studio.close_oauth()
            if hasattr(self, "catalog"):
                self.catalog.stop_scheduler()
            super().server_close()
        finally:
            if hasattr(self, "workspace_lock"):
                self.workspace_lock.release()


class Handler(BaseHTTPRequestHandler):
    server_version = "Director"

    def log_message(self, fmt, *args):
        # Request paths may contain personal search terms.
        pass

    def headers_for(self, status, kind, size, private=True):
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(size))
        self.send_header("Cache-Control", "no-store" if private else "no-cache")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; media-src 'self' blob:; font-src 'self'; connect-src 'self'; frame-ancestors 'none'; object-src 'none'; base-uri 'none'; form-action 'self'")
        
    def reply(self, data, status=200):
        body = json.dumps(data, ensure_ascii=False, allow_nan=False).encode()
        self.headers_for(status, "application/json; charset=utf-8", len(body))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def serve_file(self, path, download=False):
        if not path or not path.is_file():
            return self.reply({"error": "File not found."}, 404)
        kind = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        if path.suffix == ".js":
            kind = "text/javascript; charset=utf-8"
        size = path.stat().st_size
        start, end = 0, size - 1
        requested = self.headers.get("Range")
        partial = bool(requested and kind.startswith(("video/", "audio/")))
        if partial:
            match = re.fullmatch(r"bytes=(\d*)-(\d*)", requested)
            if match and any(match.groups()):
                a, b = match.groups()
                start = int(a) if a else max(0, size - int(b))
                end = min(size - 1, int(b)) if a and b else size - 1
            if not match or not any(match.groups()) or not (0 <= start <= end < size):
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.end_headers()
                return
        self.headers_for(206 if partial else 200, kind, end - start + 1)
        if partial:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        if kind.startswith("video/"):
            self.send_header("Accept-Ranges", "bytes")
        if download or kind in {"text/html", "image/svg+xml"} and path.parent != (ROOT / "static").resolve():
            from urllib.parse import quote
            self.send_header("Content-Disposition", "attachment; filename*=UTF-8''" + quote(path.name))
        self.end_headers()
        if self.command != "HEAD":
            with path.open("rb") as f:
                f.seek(start)
                left = end - start + 1
                while left > 0:
                    chunk = f.read(min(left, 65536))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    left -= len(chunk)

    def serve_clip_preview(self, shot_id):
        with self.server.desk.clip_preview(shot_id) as (stream, size):
            # Bound a slow reader's hold on the sole preview job and its temporary file.
            deadline = time.monotonic() + 15
            previous_timeout = self.connection.gettimeout()
            try:
                self.connection.settimeout(15)
                self.headers_for(200, "video/mp4", size)
                self.end_headers()
                for chunk in iter(lambda: stream.read(65536), b""):
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise TimeoutError
                    self.connection.settimeout(remaining)
                    self.wfile.write(chunk)
            except TimeoutError:
                self.close_connection = True
            finally:
                self.connection.settimeout(previous_timeout)

    def reject_before_body(self, message, status):
        self.close_connection = True
        self.reply({"error": message}, status)
        # On Windows, closing with an upload still arriving can reset the
        # connection and discard the rejection. Discard a small amount only
        # after the response is sent. Never parse or act on a rejected body.
        length = self.headers.get("Content-Length", "")
        if not re.fullmatch(r"[0-9]{1,10}", length):
            return
        remaining = min(int(length), 65536)
        budget = 0.1
        deadline = time.monotonic() + budget
        try:
            while remaining:
                # Adding the budget to a large clock value can round up.
                timeout = min(budget, deadline - time.monotonic())
                if timeout <= 0:
                    break
                self.connection.settimeout(timeout)
                chunk = self.rfile.read1(remaining)
                if not chunk:
                    break
                remaining -= len(chunk)
        except OSError:
            pass  # The peer can close as soon as it receives the error.

    def dispatch(self):
        server = self.server
        host = self.headers.get("Host", "")
        if host != urlsplit(server.origin).netloc:
            return self.reject_before_body("Use the local Director URL printed at launch.", 403)
        parsed = urlsplit(self.path)
        path = unquote(parsed.path)
        if path.rstrip("/") == RELEVANCE_PATH:
            path = RELEVANCE_PATH
        method = "GET" if self.command == "HEAD" else self.command
        combined = path.startswith("/api/gamebrain/") or path == "/studio/gamebrain/launch"
        clip_action = re.fullmatch(r"/api/shots/([^/]+)/(frame|cuts)", path) if method == "POST" else None
        params = {}
        # 74 selected titles, the original seven title facets, seven library
        # controls, and one selection per reported shot metadata field.
        query_limit = 93 if method == "GET" and path == "/api/shots" else 80
        query_pairs = parse_qsl(parsed.query, keep_blank_values=True, max_num_fields=query_limit)
        for key, value in query_pairs:
            if path == "/api/shots" and method == "GET" and key in FACET_FIELDS:
                params.setdefault(key, []).append(value)
            else:
                params[key] = value
        if method != "GET":
            if self.headers.get("Origin", server.origin) != server.origin or not hmac.compare_digest(
                self.headers.get("X-Director-Token", ""), server.token
            ):
                return self.reject_before_body("Reload Director to reconnect to this workspace.", 403)
            if path == "/api/shotdeck/import-jpeg" and method == "POST":
                if self.headers.get("Origin") != server.origin:
                    return self.reject_before_body("Import the JPEG from the local Director workspace.", 403)
                if self.headers.get_content_type() != "image/jpeg":
                    return self.reject_before_body("Choose an original ShotDeck JPEG.", 415)
                size = int(self.headers.get("Content-Length", "0"))
                return self.reply(receive_reference_jpeg(server.catalog, self.rfile, size, query_pairs), 201)
            if path == "/api/shotdeck/import" and method == "POST":
                if self.headers.get("Origin") != server.origin:
                    return self.reject_before_body("Import the deck from the local Director workspace.", 403)
                if self.headers.get_content_type() != "application/zip":
                    return self.reject_before_body("Choose a ShotDeck ZIP.", 415)
                size = int(self.headers.get("Content-Length", "0"))
                if size > MAX_ARCHIVE:
                    return self.reject_before_body("ShotDeck ZIPs can be up to 256 MiB.", 413)
                return self.reply(receive_deck(server.catalog, self.rfile, size, params), 201)
            if self.headers.get_content_type() != "application/json":
                return self.reject_before_body("Expected JSON.", 415)
            size = int(self.headers.get("Content-Length", "0"))
            limit = 4096 if clip_action else {"/api/shotdeck/inbox/options": 4096, **SHOT_LINK_POST_LIMITS,
                     "/api/shotdeck/tuesday-drops/preview": 512,
                     "/api/color-search": COLOR_SEARCH_POST_LIMIT,
                     FRAMING_SUGGESTIONS_PATH: 512,
                     "/api/desk/clip-preview": 4096, "/api/desk/guide-media": 256 * 1024,
                     RELEVANCE_PATH: 16 * 1024,
                     "/api/live/board": 4096, "/api/live/image": 4096, "/api/live/edit": 128 * 1024,
                     "/api/live/matches": 32 * 1024}.get(path, MAX_BODY)
            if combined:
                limit = 16 * 1024 if path.endswith("/receive") else 96 * 1024
                if self.headers.get("Origin") != server.origin:
                    return self.reject_before_body("Open GameBrain from Director.", 403)
            if not 0 <= size <= limit:
                return self.reject_before_body("File exceeds the request limit.", 413)
            body = self.rfile.read(size) or b"{}"
            if combined or path in SHOT_LINK_POST_LIMITS or path in ("/api/color-search", FRAMING_SUGGESTIONS_PATH,
                                                         RELEVANCE_PATH):
                try:
                    params = json.loads(body, object_pairs_hook=unique_json_fields)
                except RecursionError as error:
                    raise ValueError("The JSON request is nested too deeply.") from error
            else:
                params = json.loads(body)
            if not isinstance(params, dict):
                raise ValueError("Expected an object.")
        if path == "/api/session" and method == "GET":
            return self.reply({"token": server.token, "version": __version__})
        if combined:
            if query_pairs:
                raise ValueError("Use the studio request body.")
            if path == "/studio/gamebrain/launch" and method == "POST":
                if params:
                    raise ValueError("Launch does not take project data.")
                return self.reply(server.combined.launch())
            return self.reply(server.combined.handle(method, path, params))
        if path in ("/api/shots", "/api/library-size") and method == "GET":
            motion = params.get("motion")
            if motion and motion not in ("clip", "matched"):
                raise ValueError("Choose local clips or stills with a matching clip.")
            availability = partial(server.desk.motion_availability, motion) if motion else None
            if path == "/api/shots":
                return self.reply(server.catalog.search(params, motion_availability=availability))
            return self.reply(server.catalog.library_size(params.get("collection"), motion_availability=availability))
        if path == "/api/shot-lifecycle" and method == "GET":
            return self.reply(server.catalog.shot_lifecycle_page(params))
        if path == "/api/shot-lifecycle" and method == "POST":
            return self.reply(server.catalog.set_shot_lifecycle(params))
        if path == "/api/visual-search" and method == "POST":
            return self.reply(server.visual_search.search(params))
        if path == "/api/color-search" and method == "POST":
            return self.reply(server.color_search.search(params))
        if path == FRAMING_SUGGESTIONS_PATH and method == "POST":
            if query_pairs:
                raise ValueError("Supply the library still in the JSON request.")
            return self.reply(server.semantic_search.suggest_framing(params))
        if path == "/api/semantic-model" and method == "GET":
            return self.reply(server.semantic_model.status())
        if path == "/api/semantic-model/install" and method == "POST":
            if self.headers.get("Origin") != server.origin:
                return self.reply({"error": "Download the model from the local Director workspace."}, 403)
            if params.keys() != {"confirmed"} or params["confirmed"] is not True:
                raise ValueError("Choose Download search model to start the one-time download.")
            return self.reply(server.semantic_model.install())
        if path == "/api/clip-content-search" and method == "POST":
            return self.reply(server.clip_content.search(params))
        if path == "/api/semantic-search" and method == "POST":
            motion = params.get("motion")
            if motion not in (None, "", "matched"):
                raise ValueError("Image content search uses stills. Choose Stills with matching clips or clear the motion filter.")
            availability = partial(server.desk.motion_availability, "matched") if motion == "matched" else None
            return self.reply(server.semantic_search.search(params, motion_availability=availability))
        if path == "/api/shot-palette" and method == "POST":
            return self.reply(server.visual_search.palette(params))
        if path == "/api/shotdeck/status" and method == "GET":
            return self.reply(server.catalog.shotdeck_status())
        if path == "/api/shotdeck/downloads" and method == "GET":
            return self.reply(deck_watch.status(server.catalog))
        if path == "/api/shotdeck/inbox/process" and method == "POST":
            return self.reply(server.catalog.sync(inbox_only=True))
        if path == "/api/shotdeck/inbox/options" and method == "POST":
            if self.headers.get("Origin") != server.origin:
                return self.reply({"error": "Change inbox settings in the local Director workspace."}, 403)
            return self.reply(server.catalog.configure_inbox(params))
        if path == "/api/shotdeck/feed" and method == "GET":
            return self.reply(private_feed(server.catalog, params))
        if path == "/api/shotdeck/arrivals" and method == "GET":
            if len(params) != len(query_pairs):
                raise ValueError("Supply each arrivals query parameter once.")
            return self.reply(arrivals.page(server.catalog, params))
        if path == "/api/shotdeck/arrivals" and method == "POST":
            return self.reply(arrivals.set_read(server.catalog, params))
        if path == "/api/shotdeck/links" and method == "GET":
            if len(params) != len(query_pairs):
                raise ValueError("Supply each saved ShotDeck links query parameter once.")
            return self.reply(shot_links.page(server.catalog, server.desk.db, params))
        if path == "/api/shotdeck/links" and method == "POST":
            return self.reply(shot_links.save(server.catalog, params))
        if path == "/api/shotdeck/links/remove" and method == "POST":
            return self.reply(shot_links.remove(server.catalog, params))
        if path == "/api/shotdeck/links/attach" and method == "POST":
            if self.headers.get("Origin") != server.origin:
                return self.reply({"error": "Match the shot from the local Director workspace."}, 403)
            return self.reply(server.catalog.attach_shot_link(params))
        if path == "/api/titles" and method == "GET":
            if params.keys() - {"collection", "facets", *TITLE_FILTER_FIELDS}:
                raise ValueError("Use supported title filters.")
            if len(params) != len(query_pairs):
                raise ValueError("Supply each title query parameter once.")
            collection = params.get("collection")
            if collection not in (None, "", "all") and collection not in COLLECTION_PROVENANCE:
                raise ValueError("Choose a reference collection.")
            facets = params.get("facets")
            if facets not in (None, "1"):
                raise ValueError("Use facets=1 to include title filters.")
            media_type = params.get("media_type", "").strip()
            if media_type and media_type.casefold() != UNCLASSIFIED_MEDIA.casefold() and not media_type_metadata(media_type):
                raise ValueError("Choose Movie, TV, Commercial, Music video, or Unclassified.")
            filters = {key: params[key] for key in TITLE_FILTER_FIELDS if key in params}
            return self.reply(server.catalog.titles(collection, filters=filters, include_facets=facets == "1"))
        if path == "/api/discover" and method == "GET":
            return self.reply(discover(server.catalog, params.get("collection", "all")))
        if path == "/api/title-details" and method == "GET":
            return self.reply(server.title_details.list(params))
        if path == "/api/title-details" and method == "POST":
            return self.reply(server.title_details.save(params))
        if path == "/api/shots" and method == "POST":
            return self.reply(server.catalog.import_shot(params), 201)
        if clip_action:
            shot_id, action = clip_action.groups()
            if action == "frame":
                result = server.desk.capture_frame(shot_id, params)
                return self.reply(result, 201 if result["created"] else 200)
            if params:
                raise ValueError("Choose a saved local clip to find cuts.")
            return self.reply(server.desk.clip_cuts(shot_id))
        if path.startswith("/api/shots/") and method == "GET":
            shot = server.catalog.get(path.removeprefix("/api/shots/"))
            return self.reply(shot or {"error": "Shot not found."}, 200 if shot else 404)
        if path.startswith("/api/shots/") and method == "PUT":
            return self.reply(server.catalog.update_shot(path.removeprefix("/api/shots/"), params))
        if path == "/api/sources" and method == "GET":
            return self.reply(server.catalog.source_status())
        if path == "/api/sources" and method == "POST":
            return self.reply(server.catalog.configure_sources(params))
        if path == "/api/shotdeck/tuesday-drops" and method == "POST":
            feed = server.shotdeck_notices
            return self.reply(local_matches(server.catalog, feed.recent(), previews=feed.refresh_enabled))
        if path == "/api/shotdeck/tuesday-drops/preview" and method == "POST":
            return self.reply(server.article_previews.get(params))
        if path == "/api/sync" and method == "POST":
            return self.reply(server.catalog.sync())
        if method == "GET" and (match := re.fullmatch(r"/api/studio/boards/([0-9a-f]{32})/deck\.zip", path)):
            with server.studio.export_deck(match[1], params.get("revision")) as archive:
                return self.serve_file(archive, download=True)
        if method == "POST" and (match := re.fullmatch(r"/api/studio/boards/([0-9a-f]{32})/import-clip", path)):
            return self.reply(server.studio.import_production_clip(match[1], params, server.desk))
        if method == "POST" and (match := re.fullmatch(r"/api/studio/boards/([0-9a-f]{32})/import-higgsfield-clip", path)):
            if self.headers.get("Origin") != server.origin:
                return self.reply({"error": "Import the completed job from the local Director workspace."}, 403)
            return self.reply(server.studio.import_higgsfield_clip(match[1], params, server.desk))
        if method == "POST" and (match := re.fullmatch(r"/api/studio/boards/([0-9a-f]{32})/attach-library-clip", path)):
            if self.headers.get("Origin") != server.origin:
                return self.reply({"error": "Attach a clip from the local Director workspace."}, 403)
            return self.reply(server.studio.attach_library_clip(match[1], params, server.desk))
        if path.startswith("/api/studio/"):
            return self.reply(server.studio.handle(method, path, params))
        if path.startswith("/api/sharing/"):
            return self.reply(server.sharing.handle(method, path, params))
        if method == "POST" and path.startswith("/api/live/"):
            review = server.live_review
            actions = {"board": review.board, "image": review.image, "edit": review.edit, "matches": review.matches}
            if action := actions.get(path.removeprefix("/api/live/")):
                return self.reply(action(params))
        if path == "/api/chat-skills" and method == "GET":
            return self.reply({"skills": server.chats.skills(), "private_skills": server.knowledge.private_chat_skills()})
        if re.fullmatch(r"/api/chat/[0-9a-f]{32}", path):
            return self.reply(server.chats.handle(method, path.split("/")[-1], params))
        if path == "/api/desk/clip-preview" and method == "POST":
            return self.serve_clip_preview(params.get("id"))
        if path.startswith("/api/desk/"):
            return self.reply(server.desk.handle(method, path, params))
        if path == "/api/knowledge" or path.startswith("/api/knowledge/"):
            return self.reply(server.knowledge.handle(method, path, params))
        if method == "GET":
            if path.startswith("/media/"):
                return self.serve_file(server.catalog.media_path(path[7:]))
            if kit := re.fullmatch(r"(/exports/[a-f0-9]{32})\.cinematic\.zip", path):
                if self.headers.get("Sec-Fetch-Site", "none") not in {"none", "same-origin"}:
                    return self.reply({"error": "Open the rendered film in Director."}, 403)
                with cinematic_kit(server.studio.file(kit[1] + ".mp4"), server.studio.file(kit[1] + ".json")) as file:
                    return self.serve_file(file, True)
            if path.startswith("/exports/"):
                return self.serve_file(server.studio.file(path))
            if path.startswith("/knowledge-files/"):
                return self.serve_file(server.knowledge.file(path), True)
            if path.startswith("/clips/"):
                return self.serve_file(server.desk.file(path))
            root = (ROOT / "static").resolve()
            static = (root / ("index.html" if path == "/" else path.lstrip("/"))).resolve()
            if static.is_relative_to(root):
                return self.serve_file(static)
        self.reply({"error": "Unknown route."}, 404)

    def handle_request(self):
        try:
            self.dispatch()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass
        except (HiggsfieldReconnectRequired, StudioProblem) as exc:
            self.reply({"error": str(exc), "code": exc.code}, exc.status)
        except (ValueError, KeyError, FileNotFoundError, TypeError) as exc:
            status = getattr(exc, "status", 404 if isinstance(exc, (KeyError, FileNotFoundError)) else 400)
            self.reply({"error": str(exc)}, status)
        except Exception as exc:
            if getattr(exc, "status", None) in HTTPStatus._value2member_map_:
                self.reply({"error": str(exc)}, exc.status)
            else:
                print(f"Director request failed ({type(exc).__name__})", file=sys.stderr)
                self.reply({"error": "Director could not finish this request. Check the local server."}, 500)

    do_GET = do_HEAD = do_POST = do_PUT = do_DELETE = handle_request


def main():
    parser = argparse.ArgumentParser(description="Run Director locally.")
    parser.add_argument("--port", type=int, default=7123, help="Local port (0 chooses a free one)")
    parser.add_argument("--data-dir", type=Path, default=default_data_dir(ROOT))
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--offline", action="store_true", help="Disable the background feed scheduler")
    parser.add_argument("--sync", action="store_true", help="Check the private deck inbox and configured feeds once and exit")
    parser.add_argument("--due-only", action="store_true", help="With --sync, refresh remote feeds only when due")
    parser.add_argument("--index-search", action="store_true",
                        help="With --sync, index new local stills and clips using the installed search model")
    parser.add_argument("--tuesday-drops", action="store_true", help="With --sync, also check ShotDeck's public release notices when due")
    options = parser.parse_args()
    if options.index_search and not options.sync:
        parser.error("--index-search requires --sync")
    if options.due_only and not options.sync:
        parser.error("--due-only requires --sync")
    if options.tuesday_drops and (not options.sync or options.offline):
        parser.error("--tuesday-drops requires --sync without --offline")
    if options.sync:
        result = sync_once(Catalog(options.data_dir.resolve()), options.due_only, options.tuesday_drops, options.index_search)
        print(json.dumps(result, indent=2))
        if result["status"] not in {"complete", "already_running"}:
            parser.exit(1)
        return
    try:
        server = LocalServer(options.port, options.data_dir.resolve(), not options.offline)
    except WorkspaceInUse as error:
        running_version = error.running_version()
        if running_version == __version__ and not options.no_browser and webbrowser.open(error.url):
            return
        parser.exit(2, error.handoff_message(running_version, __version__) + "\n")
    with server:
        print(f"Director is ready at {server.origin}/  |  Ctrl+C to close", flush=True)
        if not options.no_browser:
            threading.Timer(.25, webbrowser.open, args=(server.origin,)).start()
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass

