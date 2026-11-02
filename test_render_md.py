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
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parent
loader = importlib.machinery.SourceFileLoader("render_md", str(ROOT / "render-md"))
spec = importlib.util.spec_from_loader(loader.name, loader)
render_md = importlib.util.module_from_spec(spec)
loader.exec_module(render_md)


class BrowserTests(unittest.TestCase):
    def test_native_browser_commands(self):
        url = "http://127.0.0.1:3033/"
        for platform, command in (("linux", "xdg-open"), ("darwin", "open")):
            with self.subTest(platform=platform):
                with patch.object(render_md.sys, "platform", platform):
                    with patch.object(render_md.subprocess, "run") as launch:
                        render_md.open_browser(url)
                launch.assert_called_once_with([command, url], check=True)

    def test_windows_uses_default_url_handler(self):
        url = "http://127.0.0.1:3033/"
        with patch.object(render_md.sys, "platform", "win32"):
            with patch.object(render_md.os, "startfile", create=True) as launch:
                render_md.open_browser(url)
        launch.assert_called_once_with(url)

    def test_browser_failures_are_logged_without_raising(self):
        failures = (
            FileNotFoundError(2, "No such file or directory", "xdg-open"),
            PermissionError(13, "Permission denied", "xdg-open"),
            subprocess.CalledProcessError(1, ["xdg-open", "http://127.0.0.1:3033/"]),
        )
        for failure in failures:
            with self.subTest(failure=failure):
                with patch.object(render_md.sys, "platform", "linux"):
                    with patch.object(render_md.subprocess, "run", side_effect=failure):
                        with contextlib.redirect_stderr(io.StringIO()) as errors:
                            render_md.open_browser("http://127.0.0.1:3033/")
                self.assertIn("Could not open browser", errors.getvalue())
                self.assertIn("xdg-open", errors.getvalue())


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
            target=self.server.serve_forever,
            kwargs={"poll_interval": 0.05},
            daemon=True,
        )
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(self.server.shutdown)
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    def get(self, path="/", method="GET"):
        with urlopen(Request(self.url + path, method=method), timeout=3) as response:
            return response.headers, response.read().decode("utf-8")

    def run_main(self, *arguments):
        argv = ["render-md", *arguments, str(self.markdown)]
        with patch.object(render_md.sys, "argv", argv):
            return render_md.main()

    def test_serve_opens_bound_url_without_waiting_for_browser(self):
        serving = threading.Event()
        opened = threading.Event()
        launches = []

        def open_browser(url):
            launches.append((url, serving.wait(timeout=3)))
            opened.set()

        def serve_forever(server, **kwargs):
            serving.set()
            self.assertTrue(opened.wait(timeout=3), "Browser was not opened")
            host, port = server.server_address[:2]
            self.assertNotEqual(port, 0)
            self.assertEqual(launches, [(f"http://{host}:{port}/", True)])
            raise KeyboardInterrupt

        with patch.object(render_md, "open_browser", side_effect=open_browser):
            with patch.object(
                render_md.PreviewServer,
                "serve_forever",
                autospec=True,
                side_effect=serve_forever,
            ):
                with contextlib.redirect_stdout(io.StringIO()) as output:
                    self.assertEqual(self.run_main("--serve", "--port", "0"), 0)
        self.assertIn(launches[0][0], output.getvalue())

    def test_no_open_still_serves(self):
        with patch.object(render_md.threading, "Thread") as browser_thread:
            with patch.object(render_md, "open_browser") as open_browser:
                with patch.object(
                    render_md.PreviewServer,
                    "serve_forever",
                    side_effect=KeyboardInterrupt,
                ) as serve_forever:
                    with contextlib.redirect_stdout(io.StringIO()):
                        self.assertEqual(
                            self.run_main("--serve", "--no-open", "--port", "0"), 0
                        )
        serve_forever.assert_called_once()
        browser_thread.assert_not_called()
        open_browser.assert_not_called()

    def test_static_cli_does_not_open_browser(self):
        for arguments in ((), ("--no-open",)):
            with self.subTest(arguments=arguments):
                with patch.object(render_md.threading, "Thread") as browser_thread:
                    with patch.object(render_md, "open_browser") as open_browser:
                        with contextlib.redirect_stdout(io.StringIO()) as output:
                            self.assertEqual(self.run_main(*arguments), 0)
                outfile = Path(f"{self.markdown}-preview.html")
                self.assertIn(
                    "<p>First version</p>", outfile.read_text(encoding="utf-8")
                )
                self.assertEqual(output.getvalue().strip(), str(outfile))
                browser_thread.assert_not_called()
                open_browser.assert_not_called()

    def test_static_render_and_embedded_template(self):
        self.assertEqual(render_md.template(), (ROOT / "template.html").read_text())
        outfile = render_md.render_to_file(str(self.markdown))
        document = Path(outfile).read_text(encoding="utf-8")
        self.assertIn("<p>First version</p>", document)
        args = json.dumps(
            json.dumps(
                {"built": str(self.markdown.stat().st_mtime_ns), "refresh": False}
            )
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

    def test_rebuilds_only_on_preview_requests(self):
        (self.root / "asset.txt").write_text("local asset", encoding="utf-8")
        self.start_server()
        timestamp = self.markdown.stat().st_mtime_ns + 100_000_000
        self.markdown.write_text("Second version", encoding="utf-8")
        os.utime(self.markdown, ns=(timestamp, timestamp))

        time.sleep(1.2)
        self.assertEqual(self.converter.call_count, 1)
        self.assertEqual(self.get("/asset.txt")[1], "local asset")
        self.assertEqual(self.converter.call_count, 1)

        self.assertEqual(self.get("/latest?check=1")[1], str(timestamp))
        self.assertIn("Second version", self.get()[1])
        self.assertEqual(self.converter.call_count, 2)

    def test_requests_check_mtime_including_subsecond_and_backwards_changes(self):
        self.start_server()
        timestamp = self.markdown.stat().st_mtime_ns
        # Changing only the contents must not trigger a rebuild.
        self.markdown.write_text("Second version", encoding="utf-8")
        os.utime(self.markdown, ns=(timestamp, timestamp))
        self.assertIn("First version", self.get()[1])
        self.assertEqual(self.get("/latest")[1], str(timestamp))
        self.assertEqual(self.converter.call_count, 1)

        for path in ("/?preview=1", "/latest?check=1"):
            for changed in (timestamp + 100_000_000, timestamp - 100_000_000):
                with self.subTest(path=path, timestamp=changed):
                    self.markdown.write_text(f"Version {changed}", encoding="utf-8")
                    os.utime(self.markdown, ns=(changed, changed))
                    _, content = self.get(path)
                    if path.startswith("/latest"):
                        self.assertEqual(content, str(changed))
                    else:
                        self.assertIn(f"Version {changed}", content)
                    self.assertEqual(self.get("/latest")[1], str(changed))
                    self.assertIn(f"Version {changed}", self.get()[1])
        self.assertEqual(self.converter.call_count, 5)

    def test_concurrent_preview_requests_share_one_rebuild(self):
        self.start_server()
        timestamp = self.markdown.stat().st_mtime_ns + 100_000_000
        self.markdown.write_text("Second version", encoding="utf-8")
        os.utime(self.markdown, ns=(timestamp, timestamp))

        def slow_convert(command, **kwargs):
            time.sleep(0.1)
            return self.convert(command, **kwargs)

        self.converter.side_effect = slow_convert
        paths = ("/", "/latest") * 3
        ready = threading.Barrier(len(paths))

        def request(path):
            ready.wait(timeout=3)
            return self.get(path)[1]

        with ThreadPoolExecutor(max_workers=len(paths)) as clients:
            responses = list(clients.map(request, paths))
        for path, content in zip(paths, responses):
            if path == "/latest":
                self.assertEqual(content, str(timestamp))
            else:
                self.assertIn("Second version", content)
        self.assertEqual(self.converter.call_count, 2)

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
            self.assertEqual(self.get("/latest")[1], str(timestamp))
            self.assertIn("conversion failed", errors.getvalue())
            self.assertEqual(self.get()[1], original)

            self.markdown.unlink()
            self.assertEqual(self.get("/latest")[1], str(timestamp))
            self.assertEqual(self.get()[1], original)

            self.converter.side_effect = self.convert
            self.markdown.write_text("Recovered version", encoding="utf-8")
            os.utime(self.markdown, ns=(changed, changed))
            self.assertEqual(self.get("/latest")[1], str(changed))
        self.assertIn("Recovered version", self.get()[1])


if __name__ == "__main__":
    unittest.main()
