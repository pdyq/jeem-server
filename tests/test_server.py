#!/usr/bin/env python3
"""Server integration tests for Jeem staging and update manifests."""

from __future__ import annotations

import io
import json
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import jeem_server  # noqa: E402


def make_zip(legacy: bool = False, version: str = "2.3.4", signed: bool = False) -> bytes:
    buffer = io.BytesIO()
    manifest = {
        "name": "Test App",
        "version": version,
        "b2g_features": {
            "version": version,
            "origin": "test-origin",
            "permissions": {"webapps-manage": {}},
        },
    }
    if legacy:
        manifest = {"name": "Test App", "version": version}
    name = "manifest.webapp" if legacy else "manifest.webmanifest"
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(name, json.dumps(manifest))
        archive.writestr("js/app.js", "console.log('test');\n")
        if signed:
            archive.writestr("META-INF/manifest.mf", "fixture")
            archive.writestr("META-INF/zigbert.sf", "fixture")
            archive.writestr("META-INF/zigbert.rsa", "fixture")
    return buffer.getvalue()


class ServerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.catalog = jeem_server.Catalog(Path(self.temp.name), "http://127.0.0.1:8765", True, 600)
        self.server = jeem_server.JeemServer(
            ("127.0.0.1", 0), jeem_server.Handler, self.catalog, ROOT / "static", None
        )
        self.port = self.server.server_address[1]
        self.base = f"http://127.0.0.1:{self.port}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        self.temp.cleanup()

    def request(self, path: str, data: bytes | None = None, headers: dict | None = None):
        request = urllib.request.Request(self.base + path, data=data, headers=headers or {})
        return urllib.request.urlopen(request, timeout=5)

    def test_stage_signs_and_serves(self) -> None:
        result = self.catalog.stage(make_zip())
        self.assertRegex(result["code"], r"^[0-9]{4}$")
        self.assertFalse(result["signed"])
        self.assertIn("/apps/", result["update_url"])

        with self.request(f"/api/apps/{result['code']}") as response:
            payload = json.loads(response.read())
        self.assertEqual(payload["name"], "Test App")
        self.assertEqual(payload["version"], "2.3.4")
        self.assertIn(result["namespace"], payload["update_url"])
        self.assertEqual(payload["base_url"], "http://127.0.0.1:8765")
        self.assertEqual(payload["lan_ip"], "127.0.0.1")
        self.assertEqual(payload["port"], 8765)

        with self.request(f"/apps/{result['namespace']}/update.webmanifest") as response:
            update = json.loads(response.read())
        self.assertEqual(update["version"], "2.3.4")
        self.assertEqual(update["b2g_features"]["origin"], "test-origin")
        self.assertEqual(update["packaged_size"], result["size"])

        with self.request(f"/apps/{result['namespace']}/application.zip") as response:
            package = response.read()
        with zipfile.ZipFile(io.BytesIO(package)) as archive:
            names = set(archive.namelist())
        lowered = {name.lower() for name in names}
        for name in jeem_server.SIGNATURE_NAMES:
            self.assertIn(name, lowered)

    def test_http_upload_and_errors(self) -> None:
        with self.request("/api/stage", data=make_zip(), headers={"Content-Type": "application/zip"}) as response:
            result = json.loads(response.read())
        self.assertEqual(response.status, 201)
        self.assertRegex(result["code"], r"^[0-9]{4}$")
        with self.assertRaises(urllib.error.HTTPError) as caught:
            self.request("/api/stage", data=b"not a zip", headers={"Content-Type": "application/zip"})
        self.assertEqual(caught.exception.code, 400)
        caught.exception.close()
        with self.assertRaises(urllib.error.HTTPError) as missing:
            self.request("/api/apps/0000")
        self.assertEqual(missing.exception.code, 404)
        missing.exception.close()

    def test_legacy_update_manifest(self) -> None:
        result = self.catalog.stage(make_zip(legacy=True, version="1.5.0", signed=True))
        with self.request(f"/apps/{result['namespace']}/update.webmanifest") as response:
            update = json.loads(response.read())
        self.assertEqual(update["version"], "1.5.0")
        self.assertNotIn("b2g_features", update)
        self.assertEqual(update["type"], "web")

    def test_no_sign_mode_rejects_unsigned(self) -> None:
        catalog = jeem_server.Catalog(Path(self.temp.name), "http://127.0.0.1:8765", False, 600)
        with self.assertRaises(jeem_server.StageError):
            catalog.stage(make_zip())

    def test_config_and_health(self) -> None:
        with self.request("/health") as response:
            self.assertEqual(response.status, 200)
        with self.request("/api/config") as response:
            config = json.loads(response.read())
        self.assertEqual(config["base_url"], "http://127.0.0.1:8765")
        self.assertEqual(config["lan"]["port"], 8765)
        self.assertEqual(config["public_url"], self.base)
        self.assertTrue(config["auto_sign"])
        self.assertFalse(config["jeem"]["available"])

    def test_desktop_page(self) -> None:
        with self.request("/") as response:
            html = response.read()
        self.assertIn(b"Stage package", html)
        self.assertIn(b"Jeem", html)
        with self.request("/style.css") as response:
            self.assertEqual(response.status, 200)
        with self.request("/app.js") as response:
            self.assertEqual(response.status, 200)
        with self.request("/jscalated-installer.js") as response:
            self.assertEqual(response.status, 200)
            self.assertIn(b"installPackage", response.read())

    def test_release_install_routes(self) -> None:
        release = jeem_server.prepare_release(
            ROOT / "releases" / "Jeem.zip",
            "http://192.168.1.5:8002",
            True,
            Path(self.temp.name) / "release",
            "https://example.com/Jeem.zip",
        )
        self.assertIsNotNone(release)
        self.server.release = release
        with self.request("/api/config") as response:
            config = json.loads(response.read())
        self.assertTrue(config["jeem"]["available"])
        self.assertEqual(config["jeem"]["package_url"], "https://example.com/Jeem.zip")
        with self.request("/jeem/update.webmanifest") as response:
            update = json.loads(response.read())
        self.assertEqual(update["package_path"], "https://example.com/Jeem.zip")
        with self.request("/jeem/application.zip") as response:
            package = response.read()
        self.assertTrue(package)

    def test_release_defaults_to_github_latest(self) -> None:
        self.assertIn(
            "github.com/pdyq/Jeem/releases/latest/download/Jeem-signature-fixture.zip",
            jeem_server.DEFAULT_RELEASE_URL,
        )
        release = jeem_server.prepare_release(
            ROOT / "releases" / "Jeem.zip",
            "http://192.168.1.5:8002",
            True,
            Path(self.temp.name) / "release",
        )
        self.assertIsNotNone(release)
        self.assertEqual(release["package_url"], jeem_server.DEFAULT_RELEASE_URL)
        self.assertEqual(
            release["manifest"]["package_path"], jeem_server.DEFAULT_RELEASE_URL
        )


if __name__ == "__main__":
    unittest.main()
