#!/usr/bin/env python3
"""Jeem LAN staging server for KaiOS AppsManager installs.

It accepts a raw application ZIP, applies the local signature *test fixture*
unless the ZIP already contains signature metadata, builds a stable update
manifest, and returns a four-digit code for the phone. Standard library only.
"""

from __future__ import annotations

import argparse
import collections
import contextlib
import hashlib
import json
import os
import re
import secrets
import shutil
import socket
import sys
import tempfile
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
MAX_UPLOAD = 100 * 1024 * 1024
MAX_MANIFEST = 1024 * 1024
MAX_UNCOMPRESSED = 64 * 1024 * 1024
MAX_MEMBERS = 2000
MAX_MEMBER_NAME = 512
DEFAULT_TTL = 600
DEFAULT_PORT = 8002
DEFAULT_JEEM_ZIP = RELEASES / "Jeem.zip"
DEFAULT_RELEASE_URL = "https://github.com/pdyq/Jeem/releases/latest/download/Jeem-signature-fixture.zip"
CODE_MIN = 1000
CODE_MAX = 9999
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


def preflight(package: Path) -> None:
    """Reject a ZIP by its central directory before anything decompresses it.

    The declared file_size values are what archive.read() will allocate, so
    trusting them keeps a small upload from expanding into main memory.
    """
    with zipfile.ZipFile(package) as archive:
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


def read_manifest(package: Path) -> tuple[dict, str]:
    if not package.is_file():
        raise StageError("The uploaded package was not written to disk.")
    if not zipfile.is_zipfile(package):
        raise StageError("The uploaded file is not a valid ZIP.")
    preflight(package)
    with zipfile.ZipFile(package) as archive:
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


def has_signature(package: Path) -> bool:
    if not zipfile.is_zipfile(package):
        return False
    with zipfile.ZipFile(package) as archive:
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
    package: Path,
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
    size = package.stat().st_size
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
        if has_signature(package):
            shutil.copyfile(package, temp)
            was_signed = True
        else:
            if not auto_sign:
                return None
            sign.generate(package, None, temp)
            was_signed = False
        manifest, manifest_name = read_manifest(temp)
        legacy = manifest_name == "manifest.webapp"
        os.replace(temp, target)
        manifest_url = f"{base_url}/jeem/update.webmanifest"
        package_url = release_url or f"{base_url}/jeem/application.zip"
        update = build_update_manifest(
            target, manifest, legacy, base_url, "jeem", package_path=package_url
        )
        (release_dir / "update.webmanifest").write_text(
            json.dumps(update, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        return {
            "name": manifest["name"],
            "version": update["version"],
            "signed": was_signed,
            "size": target.stat().st_size,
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
    def __init__(
        self,
        root: Path,
        public_base: str,
        auto_sign: bool,
        ttl: int,
        staging: bool = True,
    ) -> None:
        self.root = root
        self.public_base = public_base.rstrip("/")
        self.auto_sign = auto_sign
        self.ttl = max(60, ttl)
        self.staging = staging
        self.codes: dict[str, dict] = {}
        self.lock = threading.Lock()
        self.rate: dict[str, collections.deque] = collections.defaultdict(collections.deque)
        if self.staging:
            self.root.mkdir(parents=True, exist_ok=True)
        self.sweep()

    def sweep(self) -> None:
        """Drop crash debris and packages that outlived their TTL.

        Codes live in memory only, so a restart cannot purge by code. Age is the
        only durable signal, and an orphaned namespace would otherwise stay
        downloadable at its public package URL forever.
        """
        if not self.root.exists():
            return
        cutoff = time.time() - self.ttl
        for entry in list(self.root.iterdir()):
            try:
                if entry.name.startswith((".upload-", ".sign-")):
                    shutil.rmtree(entry, ignore_errors=True)
                    continue
                if entry.stat().st_mtime < cutoff:
                    if entry.is_dir():
                        shutil.rmtree(entry, ignore_errors=True)
                    else:
                        entry.unlink()
            except OSError:
                continue

    @contextlib.contextmanager
    def upload_slot(self):
        """A temp file inside the state dir holding one incoming upload."""
        self.root.mkdir(parents=True, exist_ok=True)
        temp = Path(tempfile.mkdtemp(prefix=".upload-", dir=self.root))
        try:
            yield temp / "upload.zip"
        finally:
            shutil.rmtree(temp, ignore_errors=True)

    def allow(self, address: str) -> bool:
        now = time.time()
        with self.lock:
            bucket = self.rate[address]
            while bucket and now - bucket[0] > 60:
                bucket.popleft()
            if len(bucket) >= 20:
                return False
            bucket.append(now)
            return True

    def purge_locked(self) -> None:
        now = time.time()
        for code, entry in list(self.codes.items()):
            if now - entry["created"] > self.ttl:
                self.codes.pop(code, None)
                shutil.rmtree(self.root / entry["namespace"], ignore_errors=True)

    def stage(self, data: bytes, filename: str = "application.zip") -> dict:
        if not data:
            raise StageError("The upload was empty.")
        if len(data) > MAX_UPLOAD:
            raise StageError("The upload exceeds the 100 MiB limit.")
        with self.upload_slot() as slot:
            slot.write_bytes(data)
            return self.stage_file(slot)

    def stage_file(self, source: Path) -> dict:
        if not source.is_file():
            raise StageError("The uploaded package was not written to disk.")
        size = source.stat().st_size
        if size <= 0:
            raise StageError("The upload was empty.")
        if size > MAX_UPLOAD:
            raise StageError("The upload exceeds the 100 MiB limit.")
        if not zipfile.is_zipfile(source):
            raise StageError("The uploaded file is not a valid ZIP.")
        preflight(source)
        workdir: Optional[Path] = None
        try:
            if has_signature(source):
                signed_package = source
                was_signed = True
            else:
                if not self.auto_sign:
                    raise StageError("The ZIP is unsigned and --no-sign is enabled.")
                workdir = Path(tempfile.mkdtemp(prefix=".sign-", dir=self.root))
                signed_package = workdir / "application-signed.zip"
                sign.generate(source, None, signed_package)
                was_signed = False
            manifest, manifest_name = read_manifest(signed_package)
            legacy = manifest_name == "manifest.webapp"
            namespace = namespace_for(manifest)
            target = self.root / namespace
            target.mkdir(parents=True, exist_ok=True)
            temp_package = target / (".package-" + secrets.token_hex(4) + ".zip")
            shutil.copyfile(signed_package, temp_package)
            os.replace(temp_package, target / "application.zip")
            update = build_update_manifest(target / "application.zip", manifest, legacy, self.public_base, namespace)
            temp_update = target / (".update-" + secrets.token_hex(4) + ".json")
            temp_update.write_text(
                json.dumps(update, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
            )
            os.replace(temp_update, target / "update.webmanifest")
            with self.lock:
                self.purge_locked()
                existing = next(
                    (code for code, entry in self.codes.items() if entry["namespace"] == namespace),
                    None,
                )
                code = existing or self.new_code_locked()
                entry = {
                    "code": code,
                    "namespace": namespace,
                    "manifest": manifest,
                    "version": update["version"],
                    "created": time.time(),
                    "signed": was_signed,
                    "size": (target / "application.zip").stat().st_size,
                    "update_url": f"{self.public_base}/apps/{namespace}/update.webmanifest",
                    "package_url": f"{self.public_base}/apps/{namespace}/application.zip",
                    "name": manifest["name"],
                }
                self.codes[code] = entry
            return dict(entry)
        finally:
            if workdir is not None:
                shutil.rmtree(workdir, ignore_errors=True)

    def new_code_locked(self) -> str:
        for _ in range(200):
            code = str(secrets.randbelow(CODE_MAX - CODE_MIN + 1) + CODE_MIN)
            if code not in self.codes:
                return code
        raise StageError("No staging code is available; try again.")

    def lookup(self, code: str) -> Optional[dict]:
        with self.lock:
            self.purge_locked()
            entry = self.codes.get(code)
            return dict(entry) if entry else None

    def package_path(self, namespace: str, filename: str) -> Optional[Path]:
        if not self.staging:
            return None
        namespace = re.sub(r"[^a-z0-9-]", "", namespace.lower())
        if not namespace:
            return None
        with self.lock:
            self.purge_locked()
            live = any(entry["namespace"] == namespace for entry in self.codes.values())
        if not live:
            return None
        target = self.root / namespace / filename
        if not target.is_file():
            return None
        return target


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
    server_version = "Jeem/1.0.2"
    sys_version = ""
    timeout = 30

    def log_message(self, fmt: str, *args) -> None:
        sys.stdout.write(f"{self.client_address[0]} - {fmt % args}\n")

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
        if not catalog.allow(self.client_address[0]):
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
            self.send_error_json(413, "Upload exceeds 100 MiB.")
            return
        try:
            with catalog.upload_slot() as upload:
                written = 0
                with upload.open("wb") as handle:
                    while written < length:
                        chunk = self.rfile.read(min(64 * 1024, length - written))
                        if not chunk:
                            break
                        written += len(chunk)
                        handle.write(chunk)
                if written != length:
                    self.send_error_json(400, "Upload was truncated.")
                    return
                result = catalog.stage_file(upload)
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
                "version": "1.0.2",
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
                "ttl": self.server.catalog.ttl,
                "max_upload": MAX_UPLOAD,
                "max_uncompressed": MAX_UNCOMPRESSED,
                "version": "1.0.2",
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
            package = self.server.catalog.package_path(match.group(1), match.group(2))
            if not package:
                self.send_error_json(404, "Staged package not found.")
                return
            if match.group(2) == "application.zip":
                self.send_file(package, "application/zip", head_only)
                return
            if match.group(2) == "update.webmanifest":
                try:
                    update = json.loads(package.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError):
                    self.send_error_json(500, "Could not read the update manifest.")
                    return
                update["package_path"] = f"{origin}/apps/{match.group(1)}/application.zip"
                self.send_manifest(update, head_only)
                return
            self.send_file(package, "application/x-web-app-manifest+json; charset=utf-8", head_only)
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


def serve(args: argparse.Namespace) -> int:
    public_base = make_public_base(args.host, args.port, args.base_url)
    catalog = Catalog(
        Path(args.state_dir), public_base, not args.no_sign, args.ttl, staging=not args.no_stage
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
    if args.zip:
        if not catalog.staging:
            print("Ignoring --zip because staging is disabled.", file=sys.stderr)
        else:
            entry = catalog.stage_file(Path(args.zip))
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
    serve_parser.add_argument("--state-dir", default=str(ROOT / "staging"))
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
