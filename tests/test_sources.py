"""Where the components come from: GitHub and Hugging Face often cannot be reached from mainland China."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import sys
import threading
import unittest
from urllib.parse import urlsplit

import support  # noqa: F401
from rift_frame import setup

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "desktop"))
import verify_sources  # noqa: E402

DOMESTIC = {"modelscope.cn", "slassgear.com"}


class SourcesTest(unittest.TestCase):
    def test_every_component_can_be_downloaded_in_mainland_china(self):
        for row in setup.components()["components"]:
            with self.subTest(row["id"], platform=row["platform"]):
                # The sources are tried in order, so a domestic one in front also spares the wait for the others.
                first = urlsplit(verify_sources.address(row["sources"][0], row["files"][0]))
                self.assertIn(first.hostname, DOMESTIC)

    def test_an_address_of_our_own_names_the_component_and_its_version(self):
        for row in setup.components()["components"]:
            for source in row["sources"]:
                if source["type"] == "url":
                    with self.subTest(source["base"]):
                        self.assertRegex(source["base"], rf"/(sg-)?{row['id']}/{row['version']}/$")


class Site(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/gone":
            return self.send_error(404)
        whole = self.path == "/whole"
        self.send_response(200 if whole else 206)
        self.send_header("Content-Length", "1000" if whole else "1")
        if not whole:
            self.send_header("Content-Range", "bytes 0-0/1000")
        self.end_headers()
        self.wfile.write(b"x")

    def log_message(self, *_):
        pass


class VerifySourcesTest(unittest.TestCase):
    def test_an_address_counts_only_with_the_pinned_size_and_ranges(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), Site)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        check = lambda path, size=1000: verify_sources.problem(f"http://127.0.0.1:{server.server_address[1]}{path}", size, 5)
        self.assertIsNone(check("/file"))
        self.assertEqual(check("/file", 999), "1000 bytes instead of 999")
        self.assertEqual(check("/gone"), "HTTP 404")
        self.assertIn("no ranges", check("/whole"))


if __name__ == "__main__":
    unittest.main()
