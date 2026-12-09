#!/usr/bin/env python3
"""Jeem LAN staging server for KaiOS AppsManager installs.

It accepts a raw application ZIP, applies the local signature *test fixture*
unless the ZIP already contains signature metadata, builds a stable update
manifest, and returns a four-digit code for the phone. Standard library only.
"""

from __future__ import annotations

import argparse
import collections
import hashlib
import hmac
import io
import ipaddress
import json
import os
import re
import secrets
import socket
import sys
import threading
import time
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Optional
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent
STATIC = ROOT / "static"
RELEASES = ROOT / "releases"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import sign  # noqa: E402

MANIFEST_NAMES = ("manifest.webmanifest", "manifest.webapp")
SIGNATURE_NAMES = {
    "meta-inf/manifest.mf",
    "meta-inf/zigbert.sf",
    "meta-inf/zigbert.rsa",
}
MAX_UPLOAD = 32 * 1024 * 1024
MAX_STAGED = 64 * 1024 * 1024
MAX_CONCURRENT_UPLOADS = 4
MAX_MANIFEST = 1024 * 1024
MAX_UNCOMPRESSED = 64 * 1024 * 1024
MAX_MEMBERS = 2000
MAX_MEMBER_NAME = 512
DEFAULT_TTL = 180
DELIVERY_GRACE = 60
DEFAULT_PORT = 8002
DEFAULT_JEEM_ZIP = RELEASES / "Jeem.zip"
DEFAULT_RELEASE_URL = "https://github.com/pdyq/Jeem/releases/latest/download/Jeem-signature-fixture.zip"
CODE_MIN = 1000
CODE_MAX = 9999
LOG_LOCK = threading.Lock()
STATIC_TYPES = {
    ".css": "text/css; charset=utf-8",
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".png": "image/png",
    ".svg": "image/svg+xml; charset=utf-8",
    ".webmanifest": "application/x-web-app-manifest+json; charset=utf-8",
}


class StageError(ValueError):
    """A user-facing staging failure."""


class AuthError(Exception):
    """A staging request that lacks a valid token."""


def slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", str(name or "app").lower()).strip("-")
    return (slug[:28] or "app")


def namespace_for(manifest: dict) -> str:
    features = manifest.get("b2g_features") if isinstance(manifest.get("b2g_features"), dict) else {}
    origin = features.get("origin") or manifest.get("origin") or ""
    identity = "|".join((
        str(manifest.get("name") or ""),
        str(manifest.get("id") or manifest.get("package_id") or ""),
        str(origin),
    ))
    digest = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:10]
    return f"{slugify(manifest.get('name'))}-{digest}"


def preflight(data: bytes) -> None:
    """Reject a ZIP by its central directory before anything decompresses it.

    The declared file_size values are what archive.read() will allocate, so
    trusting them keeps a small upload from expanding into main memory.
    """
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        infos = archive.infolist()
        if len(infos) > MAX_MEMBERS:
            raise StageError(f"The ZIP has more than {MAX_MEMBERS} entries.")
        total = 0
        for info in infos:
            name = info.filename
            if not name or len(name) > MAX_MEMBER_NAME:
                raise StageError("The ZIP contains an unsupported member name.")
            if name.startswith("/") or "\\" in name or "\r" in name or "\n" in name:
                raise StageError(f"Unsafe ZIP member path: {name!r}")
            if any(part == ".." for part in name.split("/")):
                raise StageError(f"Unsafe ZIP member path: {name!r}")
            total += info.file_size
            if total > MAX_UNCOMPRESSED:
                raise StageError(
                    f"The ZIP expands past the {MAX_UNCOMPRESSED // (1024 * 1024)} MiB limit."
                )


def read_manifest(data: bytes) -> tuple[dict, str]:
    if not zipfile.is_zipfile(io.BytesIO(data)):
        raise StageError("The uploaded file is not a valid ZIP.")
    preflight(data)
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        names = archive.namelist()
        if len(names) != len(set(names)):
            raise StageError("The ZIP contains duplicate member names.")
        bad = archive.testzip()
        if bad:
            raise StageError(f"The ZIP fails its CRC check at {bad}.")
        manifest_name = next((name for name in MANIFEST_NAMES if name in names), None)
        if not manifest_name:
            raise StageError("The ZIP needs manifest.webmanifest or manifest.webapp at its root.")
        info = archive.getinfo(manifest_name)
        if info.file_size > MAX_MANIFEST:
            raise StageError("The package manifest is larger than 1 MiB.")
        try:
            manifest = json.loads(archive.read(info).decode("utf-8-sig"))
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise StageError(f"Invalid {manifest_name}: {error}") from error
    if not isinstance(manifest, dict) or not isinstance(manifest.get("name"), str) or not manifest["name"].strip():
        raise StageError("The manifest must be a JSON object with a non-empty name.")
    return manifest, manifest_name


def has_signature(data: bytes) -> bool:
    if not zipfile.is_zipfile(io.BytesIO(data)):
        return False
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        names = {name.lower() for name in archive.namelist()}
    return SIGNATURE_NAMES.issubset(names)


def package_features(manifest: dict, legacy: bool) -> Optional[dict]:
    if not legacy:
        value = manifest.get("b2g_features")
        return value if isinstance(value, dict) else None
    features = {}
    for key in (
        "developer", "permissions", "default_locale", "locales", "activities",
        "messages", "inputs", "redirects", "serviceworker", "dependencies",
        "version",
    ):
        if key in manifest:
            features[key] = manifest[key]
    return features or None


def build_update_manifest(
    size: int,
    manifest: dict,
    legacy: bool,
    base_url: str,
    namespace: str,
    package_path: Optional[str] = None,
) -> dict:
    features = package_features(manifest, legacy)
    version = manifest.get("version")
    if not version and isinstance(features, dict):
        version = features.get("version")
    update = {
        "name": manifest["name"],
        "version": str(version or "1.0.0"),
        "package_path": package_path or f"{base_url}/apps/{namespace}/application.zip",
        "packaged_size": size,
        "size": size,
        "type": str(manifest.get("type") or "web"),
    }
    if not legacy and isinstance(features, dict):
        update["b2g_features"] = features
    dependencies = manifest.get("dependencies")
    if isinstance(dependencies, dict):
        update["dependencies"] = dependencies
    return update


def prepare_release(
    package: Path,
    base_url: str,
    auto_sign: bool,
    release_dir: Path = RELEASES,
    release_url: Optional[str] = DEFAULT_RELEASE_URL,
) -> Optional[dict]:
    if not package.is_file():
        return None
    release_dir.mkdir(parents=True, exist_ok=True)
    target = release_dir / "application.zip"
    temp = release_dir / (".application-" + secrets.token_hex(4) + ".zip")
    try:
        source = package.read_bytes()
        if has_signature(source):
            signed = source
            was_signed = True
        else:
            if not auto_sign:
                return None
            signed = sign.generate_bytes(source)
            was_signed = False
        manifest, manifest_name = read_manifest(signed)
        legacy = manifest_name == "manifest.webapp"
        temp.write_bytes(signed)
        os.replace(temp, target)
        manifest_url = f"{base_url}/jeem/update.webmanifest"
        package_url = release_url or f"{base_url}/jeem/application.zip"
        update = build_update_manifest(
            len(signed), manifest, legacy, base_url, "jeem", package_path=package_url
        )
        (release_dir / "update.webmanifest").write_text(
            json.dumps(update, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        return {
            "name": manifest["name"],
            "version": update["version"],
            "signed": was_signed,
            "size": len(signed),
            "directory": release_dir,
            "manifest": update,
            "update_url": manifest_url,
            "package_url": package_url,
        }
    finally:
        if temp.exists():
            temp.unlink()


def guess_lan_ip() -> str:
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("192.0.2.1", 9))
        return sock.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        sock.close()


class Catalog:
    """Staged packages live in memory only; TTL expiry or a restart drops them."""

    def __init__(
        self,
        public_base: str,
        auto_sign: bool,
        ttl: int,
        staging: bool = True,
        token: Optional[str] = None,
        max_staged: int = MAX_STAGED,
    ) -> None:
        self.public_base = public_base.rstrip("/")
        self.auto_sign = auto_sign
        self.ttl = max(60, ttl)
        self.staging = staging
        self.token = token or None
        self.max_staged = max(0, max_staged)
        self.codes: dict[str, dict] = {}
        self.by_namespace: dict[str, str] = {}
        self.total = 0
        self.lock = threading.Lock()
        self.upload_slots = threading.BoundedSemaphore(MAX_CONCURRENT_UPLOADS)
        self.rate: dict[str, collections.deque] = collections.defaultdict(collections.deque)

    @property
    def requires_token(self) -> bool:
        return bool(self.token)

    def allow(self, address: str, bucket: str = "stage", limit: int = 20) -> bool:
        now = time.time()
        key = f"{bucket}|{address}"
        with self.lock:
            stamps = self.rate[key]
            while stamps and now - stamps[0] > 60:
                stamps.popleft()
            if len(stamps) >= limit:
                return False
            stamps.append(now)
            return True

    def drop_locked(self, code: str) -> None:
        entry = self.codes.pop(code, None)
        if not entry:
            return
        self.by_namespace.pop(entry["namespace"], None)
        self.total = max(0, self.total - len(entry["package"]))

    def purge_locked(self) -> None:
        now = time.time()
        for code, entry in list(self.codes.items()):
            delivered = entry.get("delivered") or 0
            if delivered and now - delivered > DELIVERY_GRACE:
                self.drop_locked(code)
            elif now - entry["created"] > self.ttl:
                self.drop_locked(code)

    def evict_locked(self) -> None:
        while self.total > self.max_staged and self.codes:
            oldest = min(self.codes.values(), key=lambda item: item["created"])
            self.drop_locked(oldest["code"])

    def stage(self, data: bytes) -> dict:
        if not data:
            raise StageError("The upload was empty.")
        if len(data) > MAX_UPLOAD:
            raise StageError(f"The upload exceeds the {MAX_UPLOAD // (1024 * 1024)} MiB limit.")
        if not self.upload_slots.acquire(blocking=False):
            raise StageError("Another upload is in progress; try again.")
        try:
            if not zipfile.is_zipfile(io.BytesIO(data)):
                raise StageError("The uploaded file is not a valid ZIP.")
            preflight(data)
            if has_signature(data):
                package = data
                was_signed = True
            else:
                if not self.auto_sign:
                    raise StageError("The ZIP is unsigned and --no-sign is enabled.")
                package = sign.generate_bytes(data)
                was_signed = False
            if len(package) > MAX_UPLOAD:
                raise StageError("The signed package is too large to hold in memory.")
            manifest, manifest_name = read_manifest(package)
            legacy = manifest_name == "manifest.webapp"
            namespace = namespace_for(manifest)
            update = build_update_manifest(
                len(package), manifest, legacy, self.public_base, namespace
            )
            with self.lock:
                self.purge_locked()
                code = self.by_namespace.get(namespace) or self.new_code_locked()
                self.drop_locked(code)
                self.total += len(package)
                entry = {
                    "code": code,
                    "namespace": namespace,
                    "manifest": manifest,
                    "version": update["version"],
                    "created": time.time(),
                    "delivered": 0.0,
                    "signed": was_signed,
                    "size": len(package),
                    "update": update,
                    "package": package,
                    "update_url": f"{self.public_base}/apps/{namespace}/update.webmanifest",
                    "package_url": f"{self.public_base}/apps/{namespace}/application.zip",
                    "name": manifest["name"],
                }
                self.codes[code] = entry
                self.by_namespace[namespace] = code
                self.evict_locked()
                if code not in self.codes:
                    raise StageError("The staging buffer is full; try again later.")
                return self.public_entry(entry)
        finally:
            self.upload_slots.release()

    def new_code_locked(self) -> str:
        for _ in range(200):
            code = str(secrets.randbelow(CODE_MAX - CODE_MIN + 1) + CODE_MIN)
            if code not in self.codes:
                return code
        raise StageError("No staging code is available; try again.")

    @staticmethod
    def public_entry(entry: dict) -> dict:
        return {key: value for key, value in entry.items() if key not in ("package", "update")}

    def _live_locked(self, namespace: str) -> Optional[dict]:
        if not self.staging:
            return None
        namespace = re.sub(r"[^a-z0-9-]", "", namespace.lower())
        if not namespace:
            return None
        self.purge_locked()
        code = self.by_namespace.get(namespace)
        entry = self.codes.get(code) if code else None
        if not entry:
            return None
        delivered = entry.get("delivered") or 0
        if delivered and time.time() - delivered > DELIVERY_GRACE:
            self.drop_locked(code)
            return None
        return entry

    def lookup(self, code: str) -> Optional[dict]:
        with self.lock:
            self.purge_locked()
            entry = self.codes.get(code)
            if not entry or entry.get("delivered"):
                return None
            return self.public_entry(entry)

    def mark_delivered(self, namespace: str) -> None:
        """Called once the package has been handed to the phone.

        The code stops resolving immediately and the package URL only survives
        a short retry window, so a shared code installs one app, once.
        """
        namespace = re.sub(r"[^a-z0-9-]", "", namespace.lower())
        with self.lock:
            code = self.by_namespace.get(namespace)
            entry = self.codes.get(code) if code else None
            if entry and not entry.get("delivered"):
                entry["delivered"] = time.time()

    def update_manifest(self, namespace: str) -> Optional[dict]:
        with self.lock:
            entry = self._live_locked(namespace)
            return dict(entry["update"]) if entry else None

    def package_data(self, namespace: str) -> Optional[bytes]:
        with self.lock:
            entry = self._live_locked(namespace)
            return entry["package"] if entry else None


class JeemServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    # socketserver defaults to a backlog of 5, which resets connections as soon
    # as a burst arrives. A tunnel or a popular post produces exactly that.
    request_queue_size = 256

    def __init__(self, address, handler, catalog: Catalog, static: Path, release: Optional[dict] = None) -> None:
        super().__init__(address, handler)
        self.catalog = catalog
        self.static = static
        self.release = release


class Handler(BaseHTTPRequestHandler):
    server_version = "Jeem/1.2.1"
    sys_version = ""
    timeout = 30

    def log_message(self, fmt: str, *args) -> None:
        line = f"{self.client_ip()} - {fmt % args}\n"
        with LOG_LOCK:
            sys.stdout.write(line)

    def client_ip(self) -> str:
        """The requester's address, trusting the tunnel's header only on loopback."""
        peer = self.client_address[0]
        if peer in ("127.0.0.1", "::1", "::ffff:127.0.0.1"):
            forwarded = (self.headers.get("CF-Connecting-IP") or "").split(",")[0].strip()
            if forwarded:
                try:
                    return str(ipaddress.ip_address(forwarded))
                except ValueError:
                    pass
        return peer

    def authorized(self) -> bool:
        catalog = self.server.catalog
        if not catalog.requires_token:
            return True
        header = self.headers.get("Authorization") or ""
        value = header[7:].strip() if header.lower().startswith("bearer ") else ""
        if not value:
            value = (self.headers.get("X-Jeem-Token") or "").strip()
        return hmac.compare_digest(value, catalog.token or "")

    def read_body(self, length: int):
        remaining = length
        while remaining > 0:
            chunk = self.rfile.read(min(64 * 1024, remaining))
            if not chunk:
                return
            remaining -= len(chunk)
            yield chunk

    def request_origin(self) -> str:
        proto = (self.headers.get("X-Forwarded-Proto") or "http").split(",")[0].strip()
        host = (self.headers.get("X-Forwarded-Host") or self.headers.get("Host") or "127.0.0.1").split(",")[0].strip()
        if proto not in ("http", "https"):
            proto = "http"
        return f"{proto}://{host}".rstrip("/")

    def lan_parts(self) -> tuple[str, int]:
        parsed = urlsplit(self.server.catalog.public_base)
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        return parsed.hostname or "127.0.0.1", port

    def common_headers(self, mime: str, length: int, cache: str = "no-store, no-cache, must-revalidate") -> None:
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(length))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, HEAD, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Cache-Control", cache)
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        if mime.startswith("text/html"):
            self.send_header(
                "Content-Security-Policy",
                "default-src 'self'; img-src 'self' data:; style-src 'self'; "
                "script-src 'self'; connect-src 'self'; base-uri 'none'; "
                "form-action 'self'; frame-ancestors 'none'",
            )

    def send_bytes(
        self,
        status: int,
        mime: str,
        body: bytes,
        head_only: bool = False,
        cache: str = "no-store, no-cache, must-revalidate",
    ) -> None:
        self.send_response(status)
        self.common_headers(mime, len(body), cache)
        self.end_headers()
        if not head_only:
            self.wfile.write(body)

    def send_json(self, status: int, value: dict, head_only: bool = False) -> None:
        self.send_bytes(
            status,
            "application/json; charset=utf-8",
            (json.dumps(value, ensure_ascii=False) + "\n").encode("utf-8"),
            head_only,
        )

    def send_manifest(self, value: dict, head_only: bool = False) -> None:
        self.send_bytes(
            200,
            "application/x-web-app-manifest+json; charset=utf-8",
            (json.dumps(value, ensure_ascii=False) + "\n").encode("utf-8"),
            head_only,
        )

    def send_error_json(self, status: int, message: str) -> None:
        self.send_json(status, {"error": message})

    def send_redirect(self, location: str) -> None:
        self.send_response(302)
        self.send_header("Location", location)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_OPTIONS(self) -> None:  # noqa: N802
        self.send_response(204)
        self.common_headers("text/plain", 0)
        self.end_headers()

    def do_HEAD(self) -> None:  # noqa: N802
        self.route(head_only=True)

    def do_GET(self) -> None:  # noqa: N802
        self.route(head_only=False)

    def do_POST(self) -> None:  # noqa: N802
        path = urlsplit(self.path).path
        catalog = self.server.catalog
        if path != "/api/stage":
            self.send_error_json(404, "Not found")
            return
        if not catalog.staging:
            self.send_error_json(403, "Uploads are disabled on this server.")
            return
        if not catalog.allow(self.client_ip()):
            self.send_error_json(429, "Too many uploads; wait a minute.")
            return
        if self.headers.get("Transfer-Encoding"):
            self.send_error_json(411, "Send a Content-Length body.")
            return
        length_text = self.headers.get("Content-Length")
        try:
            length = int(length_text or "0")
        except ValueError:
            self.send_error_json(400, "Invalid Content-Length.")
            return
        if length <= 0:
            self.send_error_json(400, "Empty upload.")
            return
        if length > MAX_UPLOAD:
            self.send_error_json(
                413, f"Upload exceeds {MAX_UPLOAD // (1024 * 1024)} MiB."
            )
            return
        try:
            if not self.authorized():
                raise AuthError("This server requires a staging token.")
            data = b"".join(self.read_body(length))
            if len(data) != length:
                self.send_error_json(400, "Upload was truncated.")
                return
            result = catalog.stage(data)
            lan_ip, lan_port = self.lan_parts()
            result.update({
                "base_url": self.server.catalog.public_base,
                "lan_ip": lan_ip,
                "port": lan_port,
                "public_url": self.request_origin(),
                "expires_in": self.server.catalog.ttl,
                "expires_at": int(result.get("created", time.time()) + self.server.catalog.ttl),
            })
            self.send_json(201, result)
        except AuthError as error:
            self.send_error_json(401, str(error))
        except StageError as error:
            self.send_error_json(400, str(error))
        except (ValueError, zipfile.BadZipFile, FileExistsError, FileNotFoundError) as error:
            self.send_error_json(400, str(error))
        except Exception as error:  # noqa: BLE001
            self.log_message("staging error: %s", error)
            self.send_error_json(500, "Could not stage the package.")

    def route(self, head_only: bool) -> None:
        path = urlsplit(self.path).path
        origin = self.request_origin()

        if path == "/":
            self.send_static("index.html", head_only)
            return
        if path == "/desktop.html":
            self.send_redirect("/")
            return
        if path == "/favicon.ico":
            self.send_static("icons/icon-56.png", head_only)
            return
        if path in ("/app.js", "/style.css", "/jscalated-installer.js"):
            self.send_static(path.lstrip("/"), head_only)
            return
        if path.startswith("/icons/"):
            self.send_static(path.lstrip("/"), head_only)
            return
        if path == "/health":
            release = self.server.release
            self.send_json(200, {
                "ok": True,
                "service": "jeem",
                "version": "1.2.1",
                "base_url": self.server.catalog.public_base,
                "jeem_version": release["version"] if release else None,
            }, head_only)
            return
        if path == "/api/config":
            lan_ip, lan_port = self.lan_parts()
            release = self.server.release
            jeem = {"available": False}
            if release:
                jeem = {
                    "available": True,
                    "name": release["name"],
                    "version": release["version"],
                    "signed": release["signed"],
                    "size": release["size"],
                    "update_url": f"{origin}/jeem/update.webmanifest",
                    "package_url": release["package_url"],
                }
            self.send_json(200, {
                "base_url": self.server.catalog.public_base,
                "lan": {
                    "ip": lan_ip,
                    "port": lan_port,
                    "url": self.server.catalog.public_base,
                },
                "public_url": origin,
                "auto_sign": self.server.catalog.auto_sign,
                "staging": self.server.catalog.staging,
                "requires_token": self.server.catalog.requires_token,
                "ttl": self.server.catalog.ttl,
                "max_upload": MAX_UPLOAD,
                "max_staged": self.server.catalog.max_staged,
                "max_uncompressed": MAX_UNCOMPRESSED,
                "version": "1.2.1",
                "jeem": jeem,
            }, head_only)
            return
        if path == "/api/stage":
            self.send_error_json(405, "Use POST for staging.")
            return
        match = re.fullmatch(r"/api/apps/([0-9]{4})", path)
        if match:
            if not self.server.catalog.staging:
                self.send_error_json(404, "Not found")
                return
            if not self.server.catalog.allow(self.client_ip(), "lookup", 60):
                self.send_error_json(429, "Too many lookups; wait a minute.")
                return
            entry = self.server.catalog.lookup(match.group(1))
            if not entry:
                self.send_error_json(404, "Unknown or expired code.")
                return
            lan_ip, lan_port = self.lan_parts()
            self.send_json(200, {
                "code": entry["code"],
                "app": entry["name"],
                "name": entry["name"],
                "version": entry["version"],
                "namespace": entry["namespace"],
                "signed": entry["signed"],
                "size": entry["size"],
                "update_url": f"{origin}/apps/{entry['namespace']}/update.webmanifest",
                "package_url": f"{origin}/apps/{entry['namespace']}/application.zip",
                "base_url": self.server.catalog.public_base,
                "lan_ip": lan_ip,
                "port": lan_port,
                "expires_in": self.server.catalog.ttl,
                "expires_at": int(entry["created"] + self.server.catalog.ttl),
            }, head_only)
            return
        match = re.fullmatch(r"/apps/([a-z0-9-]+)/(update\.webmanifest|manifest\.webmanifest|application\.zip)", path)
        if match:
            if not self.server.catalog.staging:
                self.send_error_json(404, "Not found")
                return
            namespace = match.group(1)
            if match.group(2) == "application.zip":
                data = self.server.catalog.package_data(namespace)
                if data is None:
                    self.send_error_json(404, "Staged package not found.")
                    return
                try:
                    self.send_bytes(200, "application/zip", data, head_only)
                except (BrokenPipeError, ConnectionResetError):
                    return
                if not head_only:
                    self.server.catalog.mark_delivered(namespace)
                return
            update = self.server.catalog.update_manifest(namespace)
            if update is None:
                self.send_error_json(404, "Staged package not found.")
                return
            update["package_path"] = f"{origin}/apps/{namespace}/application.zip"
            mime = (
                "application/x-web-app-manifest+json; charset=utf-8"
                if match.group(2) == "manifest.webmanifest"
                else None
            )
            if mime:
                self.send_bytes(
                    200,
                    mime,
                    (json.dumps(update, ensure_ascii=False) + "\n").encode("utf-8"),
                    head_only,
                )
            else:
                self.send_manifest(update, head_only)
            return
        if path == "/jeem/update.webmanifest":
            release = self.server.release
            if not release:
                self.send_error_json(404, "Jeem release is not installed.")
                return
            self.send_manifest(release["manifest"], head_only)
            return
        if path == "/jeem/application.zip":
            release = self.server.release
            if not release:
                self.send_error_json(404, "Jeem release is not installed.")
                return
            self.send_file(Path(release["directory"]) / "application.zip", "application/zip", head_only)
            return
        self.send_error_json(404, "Not found")

    def send_static(self, relative: str, head_only: bool) -> None:
        base = self.server.static.resolve()
        target = (base / relative).resolve()
        if target != base and base not in target.parents:
            self.send_error_json(404, "Not found")
            return
        if not target.is_file():
            self.send_error_json(404, "Not found")
            return
        mime = STATIC_TYPES.get(target.suffix.lower(), "application/octet-stream")
        cache = "no-cache" if target.suffix.lower() == ".html" else "public, max-age=60"
        self.send_file(target, mime, head_only, cache)

    def send_file(self, path: Path, mime: str, head_only: bool, cache: str = "no-store, no-cache, must-revalidate") -> None:
        try:
            size = path.stat().st_size
            handle = path.open("rb")
        except OSError:
            self.send_error_json(404, "Not found")
            return
        try:
            self.send_response(200)
            self.common_headers(mime, size, cache)
            self.end_headers()
            if head_only:
                return
            while True:
                chunk = handle.read(128 * 1024)
                if not chunk:
                    break
                self.wfile.write(chunk)
        except (BrokenPipeError, ConnectionResetError):
            pass
        finally:
            handle.close()

def make_public_base(host: str, port: int, requested: Optional[str]) -> str:
    if requested:
        return requested.rstrip("/")
    if host in ("0.0.0.0", "::", ""):
        host = guess_lan_ip()
    return f"http://{host}:{port}"


def load_token(args: argparse.Namespace) -> Optional[str]:
    token = (args.stage_token or os.environ.get("JEEM_STAGE_TOKEN") or "").strip()
    if not token and args.stage_token_file:
        try:
            token = Path(args.stage_token_file).read_text(encoding="utf-8").strip()
        except OSError as error:
            raise StageError(f"Could not read the staging token: {error}") from error
    return token or None


def serve(args: argparse.Namespace) -> int:
    public_base = make_public_base(args.host, args.port, args.base_url)
    token = load_token(args)
    catalog = Catalog(
        public_base,
        not args.no_sign,
        args.ttl,
        staging=not args.no_stage,
        token=token,
    )
    release = None
    jeem_zip = Path(args.jeem_zip)
    if jeem_zip.is_file():
        try:
            release = prepare_release(
                jeem_zip,
                public_base,
                not args.no_sign,
                Path(args.release_dir),
                args.jeem_release_url,
            )
        except (OSError, StageError) as error:
            print(f"Jeem release warning: {error}", file=sys.stderr)
    server = JeemServer((args.host, args.port), Handler, catalog, Path(args.static_dir), release)
    print(f"Jeem server: {public_base}")
    print(f"Open on the computer: {public_base}/")
    print(f"Tunnel target: http://127.0.0.1:{args.port}")
    if release:
        print(f"Serving Jeem {release['version']} from {release['package_url']}")
    else:
        print(f"No Jeem release package at {jeem_zip}; KaiOS install is disabled.")
    if not catalog.staging:
        print("Staging disabled: serving the page and the Jeem release only.")
    else:
        access = "token required" if catalog.requires_token else "open"
        print(
            f"Staging is on ({access}); codes expire in {catalog.ttl}s, "
            f"are single use, and live in memory only."
        )
    if args.zip:
        if not catalog.staging:
            print("Ignoring --zip because staging is disabled.", file=sys.stderr)
        else:
            entry = catalog.stage(Path(args.zip).read_bytes())
            print(f"Staged {entry['name']} v{entry['version']}: code {entry['code']}")
    print("Press Ctrl+C to stop.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping.")
    finally:
        server.server_close()
    return 0


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    serve_parser = sub.add_parser("serve", help="start the staging server")
    serve_parser.add_argument("--host", default="0.0.0.0")
    serve_parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    serve_parser.add_argument("--base-url", help="phone base URL, e.g. http://192.168.1.5:8002")
    serve_parser.add_argument("--static-dir", default=str(STATIC))
    serve_parser.add_argument("--release-dir", default=str(RELEASES))
    serve_parser.add_argument("--jeem-zip", default=str(DEFAULT_JEEM_ZIP), help="current Jeem package for the KaiOS install page")
    serve_parser.add_argument(
        "--jeem-release-url",
        default=DEFAULT_RELEASE_URL,
        help="package URL used by the KaiOS update manifest (default: GitHub latest release; empty string serves the local copy)",
    )
    serve_parser.add_argument("--no-sign", action="store_true", help="reject unsigned packages")
    serve_parser.add_argument(
        "--no-stage",
        action="store_true",
        help="serve the page and the Jeem release only; reject uploads and staged packages",
    )
    serve_parser.add_argument(
        "--stage-token",
        help="require this token for uploads (or set JEEM_STAGE_TOKEN)",
    )
    serve_parser.add_argument(
        "--stage-token-file",
        help="read the upload token from this file instead of the command line",
    )
    serve_parser.add_argument("--ttl", type=int, default=DEFAULT_TTL, help="code lifetime in seconds")
    serve_parser.add_argument("--zip", help="stage this ZIP before serving")
    args = parser.parse_args(argv)
    try:
        return serve(args)
    except (OSError, StageError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
