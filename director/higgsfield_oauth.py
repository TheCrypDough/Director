"""Higgsfield CIMD authorization for the installed Director desktop app."""

import base64
from dataclasses import dataclass
import hashlib
from http.client import HTTPException
from http.server import BaseHTTPRequestHandler, HTTPServer
import ipaddress
import json
import math
import os
import re
import secrets
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from . import __version__


# Pinned to the issuer named by the protected resource metadata for /mcp.
ISSUER = "https://higgsfield.ai/_clerk"
AUTHORIZATION_URL = ISSUER + "/oauth/authorize"
TOKEN_URL = ISSUER + "/oauth/token"
RESOURCE = "https://mcp.higgsfield.ai/mcp"
SCOPES = "openid email offline_access"
DEFAULT_CLIENT_ID = "https://thecrypdough.github.io/Director/oauth/client-metadata.json"
DEFAULT_REDIRECT_URI = "http://127.0.0.1:17843/oauth/higgsfield/callback"
PENDING_SECONDS = 300
REQUEST_TIMEOUT = 10
MAX_TOKEN_RESPONSE_BYTES = 64 * 1024
RECONNECT_REQUIRED = "higgsfield_reconnect_required"
RECONNECT_MESSAGE = "Higgsfield rejected the connection. Sign in again to continue."


class OAuthError(ValueError):
    def __init__(self, message, status=409, *, code=None):
        super().__init__(message)
        self.status = status
        self.code = code


class _RejectRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, message, headers, new_url):
        return None


def _token_opener():
    return urllib.request.build_opener(urllib.request.ProxyHandler({}), _RejectRedirects())


def _invalid_refresh(error, *, refreshing):
    try:
        with error:
            if not refreshing or error.code != 400:
                return False
            problem = json.loads(error.read(MAX_TOKEN_RESPONSE_BYTES + 1))
    except (HTTPException, OSError, ValueError, RecursionError):
        return False
    return isinstance(problem, dict) and problem.get("error") == "invalid_grant"


def _clean_uri(value):
    if len(value) > 2048 or not re.fullmatch(r"[\x21-\x7e]+", value) or re.search(r"[?#\\]", value):
        raise ValueError("Invalid URI")
    parts = urllib.parse.urlsplit(value)
    path = urllib.parse.unquote(parts.path, errors="strict")
    if (not parts.hostname or parts.username is not None or not parts.path.startswith("/")
            or "\\" in path or any(part in {".", ".."} for part in path.split("/"))):
        raise ValueError("Invalid URI")
    return parts


def _validate_client_id(value):
    parts = _clean_uri(value)
    host = parts.hostname
    if not value.startswith("https://") or parts.path == "/" or "." not in host:
        raise ValueError("Invalid client ID")
    if host == "localhost" or host.endswith((".localhost", ".local")) or parts.port == 0:
        raise ValueError("Invalid client ID")
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return
    if not address.is_global:
        raise ValueError("Invalid client ID")


def _parse_redirect(value):
    parts = _clean_uri(value)
    if (not value.startswith("http://127.0.0.1:") or not parts.port
            or parts.netloc != f"127.0.0.1:{parts.port}" or parts.path.startswith("//")
            or not re.fullmatch(r"/[A-Za-z0-9._~/-]*", parts.path)):
        raise ValueError("Invalid loopback callback")
    return parts


@dataclass(repr=False)
class _Attempt:
    state: str
    verifier: str
    deadline: float
    authorization_url: str
    listener: "_CallbackServer | None" = None
    claimed: bool = False


@dataclass(repr=False)
class _Tokens:
    access: str
    refresh: str | None
    expires_at: float


class _CallbackHandler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        # The request target can contain the authorization code.
        pass

    def do_GET(self):
        host = self.headers.get_all("Host", [])
        if host != [self.server.host_header]:
            self._reply(400)
            return
        target = self.requestline.split()[1]
        path, separator, query = target.partition("?")
        if path != self.server.callback_path:
            self._reply(404)
            return
        if not separator or "#" in query or len(query) > 8192:
            self._reply(400)
            return
        self._reply(self.server.oauth._callback(self.server.attempt, query))

    def _reply(self, status):
        text = "Higgsfield is connected. Return to Director." if status == 200 else "Return to Director to check the connection."
        body = f"<!doctype html><meta charset=utf-8><title>Director</title><p>{text}</p>".encode()
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)


class _CallbackServer(HTTPServer):
    allow_reuse_address = os.name != "nt"
    timeout = 0.15

    def __init__(self, redirect, oauth, attempt):
        self.host_header = redirect.netloc
        self.callback_path = redirect.path
        self.oauth = oauth
        self.attempt = attempt
        self.stopped = threading.Event()
        super().__init__(("127.0.0.1", redirect.port), _CallbackHandler)

    def server_bind(self):
        if os.name == "nt" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def get_request(self):
        connection, address = super().get_request()
        connection.settimeout(4)
        return connection, address

    def handle_error(self, request, client_address):
        # Never print the callback request or an exception from its handling.
        pass

    def stop(self):
        self.stopped.set()
        # Wake a selector holding the listening socket so it releases the port.
        # An accepted callback uses a separate socket and can still reply.
        # A lifecycle caller can hold the OAuth lock, so never join here.
        try:
            self.socket.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self.server_close()

    def run(self):
        try:
            while not self.stopped.is_set():
                self.handle_request()
                with self.oauth.lock:
                    self.oauth._expire()
        except (OSError, ValueError):
            if not self.stopped.is_set():
                self.oauth._finish(self.attempt, message="Director's Higgsfield callback stopped. Try connecting again.")
        finally:
            self.stop()


class HiggsfieldOAuth:
    """One process-local connection. Callers share lock with account-bound MCP operations."""

    def __init__(self, *, opener=None, clock=None):
        self.lock = threading.RLock()
        self._clock = clock if clock is not None else time.monotonic
        self._opener = opener if opener is not None else _token_opener()
        legacy_token_configured = bool(os.environ.get("HIGGSFIELD_MCP_ACCESS_TOKEN"))
        self._client_id = os.environ.get("DIRECTOR_HIGGSFIELD_CLIENT_ID",
                                         "" if legacy_token_configured else DEFAULT_CLIENT_ID)
        self._redirect_uri = os.environ.get("DIRECTOR_HIGGSFIELD_REDIRECT_URI", DEFAULT_REDIRECT_URI)
        self._redirect = None
        self._config_error = None
        if self._client_id:
            try:
                _validate_client_id(self._client_id)
            except ValueError:
                self._config_error = "Set a valid public HTTPS Higgsfield client metadata URL."
            else:
                try:
                    self._redirect = _parse_redirect(self._redirect_uri)
                except ValueError:
                    self._config_error = "Set an exact http://127.0.0.1 callback with a fixed port and path."
        self._attempt = None
        self._tokens = None
        self._epoch = None
        self._failure = None
        self._closed = False

    def _cancel(self):
        attempt, self._attempt = self._attempt, None
        if attempt is not None and attempt.listener is not None:
            attempt.listener.stop()

    def _lose_connection(self, message, *, code=None):
        self._tokens = None
        self._epoch = None
        self._failure = (message, code) if message else None

    def _expire(self):
        now = self._clock()
        if self._attempt is not None and self._attempt.deadline <= now:
            self._cancel()
            self._lose_connection("The Higgsfield connection request expired. Try connecting again.")
        if self._tokens is not None and not self._tokens.refresh and self._tokens.expires_at <= now:
            self._lose_connection("The Higgsfield connection expired. Connect again.")

    def status(self):
        with self.lock:
            self._expire()
            if not self._client_id:
                return {"configured": False, "state": "unconfigured"}
            if self._config_error:
                return {"configured": True, "state": "configuration-error", "message": self._config_error}
            if self._attempt is not None:
                state = "pending"
            elif self._failure:
                message, _ = self._failure
                return {"configured": True, "state": "failed", "message": message}
            elif self._tokens is not None:
                state = "connected"
            else:
                state = "idle"
            return {"configured": True, "state": state}

    def begin(self):
        with self.lock:
            current = self.status()
            if self._closed:
                raise OAuthError("This Director workspace has closed.")
            if self._redirect is None:
                raise OAuthError(current.get("message", "Higgsfield direct authorization is not configured."))
            if self._tokens is not None:
                raise OAuthError("Disconnect the current Higgsfield connection before connecting again.")
            if self._attempt is not None and self._attempt.claimed:
                raise OAuthError("Director is finishing the Higgsfield connection.")
            if self._attempt is None:
                state, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
                digest = hashlib.sha256(verifier.encode("ascii")).digest()
                challenge = base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")
                query = urllib.parse.urlencode({"client_id": self._client_id, "response_type": "code",
                                                "redirect_uri": self._redirect_uri, "scope": SCOPES,
                                                "state": state, "code_challenge": challenge,
                                                "code_challenge_method": "S256", "resource": RESOURCE})
                attempt = _Attempt(state, verifier, self._clock() + PENDING_SECONDS, AUTHORIZATION_URL + "?" + query)
                try:
                    attempt.listener = _CallbackServer(self._redirect, self, attempt)
                    self._attempt = attempt
                    threading.Thread(target=attempt.listener.run, name="director-higgsfield-oauth", daemon=True).start()
                except (OSError, RuntimeError):
                    self._cancel()
                    message = "Director could not open the Higgsfield callback port. Free that port and try again."
                    self._lose_connection(message)
                    raise OAuthError(message) from None
                self._failure = None
            return {"authorization_url": self._attempt.authorization_url, "status": self.status()}

    def _callback(self, attempt, query):
        try:
            params = urllib.parse.parse_qs(query, keep_blank_values=True, strict_parsing=True,
                                           errors="strict", max_num_fields=16)
        except ValueError:
            return 400
        if any(len(values) != 1 for values in params.values()):
            return 400
        state = params.get("state", [""])[0]
        code = params.get("code", [""])[0]
        denied = "error" in params and bool(params["error"][0])
        if (not state.isascii() or not secrets.compare_digest(state, attempt.state)
                or params.get("iss") != [ISSUER]
                or ("error" in params and (not denied or "code" in params))
                or (not denied and not re.fullmatch(r"[\x21-\x7e]{1,4096}", code))):
            return 400
        with self.lock:
            self._expire()
            if self._attempt is not attempt or attempt.claimed:
                return 409
            attempt.claimed = True
            attempt.listener.stop()
        if denied:
            return self._finish(attempt, message="Higgsfield authorization was not completed.", failure_status=400)
        try:
            tokens = self._exchange({"grant_type": "authorization_code", "redirect_uri": self._redirect_uri,
                                     "code": code, "code_verifier": attempt.verifier})
        except OAuthError as error:
            return self._finish(attempt, message=str(error), failure_status=error.status)
        return self._finish(attempt, tokens=tokens)

    def _finish(self, attempt, tokens=None, message=None, failure_status=502):
        with self.lock:
            self._expire()
            if self._attempt is not attempt:
                return 409
            self._cancel()
            if tokens is None:
                self._lose_connection(message)
                return failure_status
            self._tokens = tokens
            self._epoch = secrets.token_urlsafe(24)
            return 200

    def _exchange(self, params, old_refresh=None):
        body = urllib.parse.urlencode({**params, "client_id": self._client_id, "resource": RESOURCE}).encode("ascii")
        request = urllib.request.Request(TOKEN_URL, data=body, method="POST", headers={
            "Accept": "application/json",
            "Content-Type": "application/x-www-form-urlencoded",
            "User-Agent": f"Director/{__version__} (OAuth client)",
        })
        try:
            with self._opener.open(request, timeout=REQUEST_TIMEOUT) as response:
                data = response.read(MAX_TOKEN_RESPONSE_BYTES + 1)
            if len(data) > MAX_TOKEN_RESPONSE_BYTES:
                raise ValueError("Oversized token response")
            result = json.loads(data)
            if not isinstance(result, dict) or str(result.get("token_type", "")).lower() != "bearer":
                raise ValueError("Invalid token type")
            access = result.get("access_token")
            refresh = result.get("refresh_token", old_refresh)
            expires = result.get("expires_in")
            if (not isinstance(access, str) or len(access) > 16384 or not re.fullmatch(r"[A-Za-z0-9._~+/-]+=*", access)
                    or (refresh is not None and (not isinstance(refresh, str)
                    or not re.fullmatch(r"[\x21-\x7e]{1,16384}", refresh)))
                    or type(expires) not in (float, int) or not math.isfinite(expires) or expires <= 0):
                raise ValueError("Invalid token response")
            return _Tokens(access, refresh, self._clock() + expires)
        except urllib.error.HTTPError as error:
            if _invalid_refresh(error, refreshing=old_refresh is not None):
                raise OAuthError("The Higgsfield connection expired. Sign in again to continue.",
                                 code=RECONNECT_REQUIRED) from None
        except (HTTPException, OSError, ValueError, OverflowError, RecursionError):
            pass
        raise OAuthError("Higgsfield could not complete the token exchange. Try again.", 502) from None

    def connection(self):
        with self.lock:
            current = self.status()
            tokens = self._tokens
            if tokens is None:
                if self._failure:
                    message, code = self._failure
                    raise OAuthError(message, code=code)
                raise OAuthError(current.get("message", "Connect your Higgsfield account in Director first."))
            if tokens.expires_at <= self._clock():
                try:
                    tokens = self._exchange({"grant_type": "refresh_token", "refresh_token": tokens.refresh},
                                            old_refresh=tokens.refresh)
                except OAuthError as error:
                    if error.status == 409:
                        self._lose_connection(str(error), code=error.code)
                    raise
                self._tokens = tokens
                self._failure = None
            return self._epoch, tokens.access

    def epoch(self):
        with self.lock:
            self._expire()
            return self._epoch

    def reject(self):
        with self.lock:
            self._lose_connection(RECONNECT_MESSAGE, code=RECONNECT_REQUIRED)

    def disconnect(self):
        with self.lock:
            self._cancel()
            self._lose_connection(None)
            return self.status()

    def close(self):
        with self.lock:
            self._closed = True
            self.disconnect()
