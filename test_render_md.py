import contextlib
import html
import importlib.machinery
import importlib.util
import io
import json
import os
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parent
loader = importlib.machinery.SourceFileLoader("render_md", str(ROOT / "render-md"))
spec = importlib.util.spec_from_loader(loader.name, loader)
render_md = importlib.util.module_from_spec(spec)
loader.exec_module(render_md)


class PreviewTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.markdown = self.root / "some notes.md"
        self.markdown.write_text("First version", encoding="utf-8")
        os.utime(self.markdown, ns=(1_700_000_000_100_000_000,) * 2)
        converter = patch.object(render_md.subprocess, "run", side_effect=self.convert)
        self.converter = converter.start()
        self.addCleanup(converter.stop)
        quiet = patch.object(render_md.PreviewHandler, "log_message")
        quiet.start()
        self.addCleanup(quiet.stop)

    def convert(self, command, **kwargs):
        content = Path(command[-1]).read_text(encoding="utf-8")
        return subprocess.CompletedProcess(
            command, 0, stdout=f"<p>{html.escape(content)}</p>", stderr=""
        )

    def start_server(self):
        self.server = render_md.PreviewServer(str(self.markdown), 0)
        self.addCleanup(self.server.server_close)
        thread = threading.Thread(
            target=self.server.serve_forever, kwargs={"poll_interval": 1}, daemon=True
        )
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(self.server.shutdown)
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    def get(self, path="/", method="GET"):
        with urlopen(Request(self.url + path, method=method), timeout=3) as response:
            return response.headers, response.read().decode("utf-8")

    def wait_for_timestamp(self, timestamp):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if self.get("/latest")[1] == str(timestamp):
                return
            time.sleep(0.05)
        self.fail("Preview did not update after the modification time changed")

    def test_static_render_and_embedded_template(self):
        self.assertEqual(render_md.template(), (ROOT / "template.html").read_text())
        outfile = render_md.render_file(str(self.markdown))
        document = Path(outfile).read_text(encoding="utf-8")
        self.assertIn("<p>First version</p>", document)
        args = json.dumps(
            json.dumps({"built": str(self.markdown.stat().st_mtime_ns), "refresh": False})
        )
        self.assertIn(f"JSON.parse({args})", document)

    def test_preview_endpoints_and_relative_assets(self):
        (self.root / "asset name.txt").write_text("local asset", encoding="utf-8")
        self.start_server()
        timestamp = self.markdown.stat().st_mtime_ns
        headers, document = self.get("/?preview=1")
        self.assertEqual(headers["Content-Type"], "text/html; charset=utf-8")
        self.assertEqual(headers["Cache-Control"], "no-store")
        self.assertIn("<p>First version</p>", document)
        args = json.dumps(json.dumps({"built": str(timestamp), "refresh": True}))
        self.assertIn(f"JSON.parse({args})", document)
        headers, latest = self.get("/latest?check=1")
        self.assertEqual(latest, str(timestamp))
        self.assertEqual(headers["Content-Type"], "text/plain; charset=utf-8")
        self.assertEqual(headers["Cache-Control"], "no-store")
        self.assertEqual(self.get("/latest", method="HEAD")[1], "")
        self.assertEqual(self.get("/asset%20name.txt")[1], "local asset")
        with self.assertRaises(HTTPError) as missing:
            self.get("/missing")
        self.addCleanup(missing.exception.close)
        self.assertEqual(missing.exception.code, 404)

    def test_polls_mtime_including_subsecond_and_backwards_changes(self):
        self.start_server()
        timestamp = self.markdown.stat().st_mtime_ns
        # Changing only the contents must not trigger a rebuild.
        self.markdown.write_text("Second version", encoding="utf-8")
        os.utime(self.markdown, ns=(timestamp, timestamp))
        time.sleep(1.2)
        self.assertEqual(self.converter.call_count, 1)
        self.assertIn("First version", self.get()[1])

        for changed in (timestamp + 100_000_000, timestamp - 100_000_000):
            with self.subTest(timestamp=changed):
                self.markdown.write_text(f"Version {changed}", encoding="utf-8")
                os.utime(self.markdown, ns=(changed, changed))
                self.wait_for_timestamp(changed)
                self.assertIn(f"Version {changed}", self.get()[1])

    def test_failed_rebuild_and_missing_source_keep_last_preview(self):
        self.start_server()
        original = self.get()[1]
        timestamp = self.markdown.stat().st_mtime_ns
        self.converter.side_effect = subprocess.CalledProcessError(
            1, "cmark-gfm", stderr="conversion failed"
        )
        changed = timestamp + 100_000_000
        self.markdown.write_text("Recovered version", encoding="utf-8")
        os.utime(self.markdown, ns=(changed, changed))
        with contextlib.redirect_stderr(io.StringIO()) as errors:
            time.sleep(1.2)
            self.assertIn("conversion failed", errors.getvalue())
            self.assertEqual(self.get("/latest")[1], str(timestamp))
            self.assertEqual(self.get()[1], original)

            self.markdown.unlink()
            time.sleep(1.2)
            self.assertEqual(self.get("/latest")[1], str(timestamp))
            self.assertEqual(self.get()[1], original)

            self.converter.side_effect = self.convert
            self.markdown.write_text("Recovered version", encoding="utf-8")
            os.utime(self.markdown, ns=(changed, changed))
            self.wait_for_timestamp(changed)
        self.assertIn("Recovered version", self.get()[1])


if __name__ == "__main__":
    unittest.main()
