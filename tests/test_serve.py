import socket
import tempfile
import threading
import unittest
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from scripts import serve

GUIDE = b"https://static.example/snapshot/epg.xml"
HEADER = b'#EXTM3U url-tvg="' + GUIDE + b'" tvg-shift="1" x-tvg-url="' + GUIDE + b'"\r\n'
BODY = '#EXTINF:-1 tvg-id="test",测试频道\r\nhttps://stream.example/test\r\n'.encode() + b'# url-tvg="' + GUIDE + b'"\n'


class ServeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for override in (patch.object(serve, "OUTPUT", self.root),
                         patch.object(serve.Handler, "log_message", lambda *args: None)):
            override.start()
            self.addCleanup(override.stop)

    def start_server(self, **settings):
        config = {"serve": {"host": "127.0.0.1", "port": 0, **settings}}
        # Let main configure a real ephemeral server, then run it on a test thread.
        with (patch.object(serve, "load_config", return_value=config),
              patch.object(serve, "setup_logging"), patch.object(serve, "print"),
              patch.object(ThreadingHTTPServer, "serve_forever", autospec=True) as run):
            serve.main([])
        server = run.call_args.args[0]
        self.address = server.server_address[:2]
        self.addCleanup(server.server_close)
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)

    def request(self, path, host="tv.example:8088", method="GET", **headers):
        conn = HTTPConnection(*self.address, timeout=3)
        try:
            conn.putrequest(method, path, skip_host=True)
            if host is not None:
                conn.putheader("Host", host)
            for key, value in headers.items():
                conn.putheader(key, value)
            conn.endheaders()
            with conn.getresponse() as response:
                return response.status, response.headers, response.read()
        finally:
            conn.close()

    def test_dashboard_rejects_invalid_or_ambiguous_host(self):
        self.start_server()
        for host in (None, "", "user@tv.example", "tv.example/path", "tv.example:0",
                     "tv.example:65536", "tv.example:abc", "tv.example:", "bad..name",
                     "-bad.example", "999.123.0.1", "[1:2]", "::1", '[::1]"',
                     "host injected", "host?x=1", "host#x", "<b>bad</b>"):
            with self.subTest(host=host):
                status, _, page = self.request("/", host)
                self.assertEqual(status, 400)
                if host:
                    self.assertNotIn(host.encode(), page)
        self.assertEqual(self.request("/", Host="other.example")[0], 400)

    def test_dynamic_epg_is_per_request_and_only_rewrites_header(self):
        self.start_server(dynamic_epg=True)
        (self.root / "countries").mkdir()
        for path in ("iptv_best.m3u", "countries/XX.m3u"):
            playlist = self.root / path
            playlist.write_bytes(HEADER + BODY)
            for host in ("tv-box.example", "192.0.2.1:8088", "[2001:db8::1]:9000", "[::1]"):
                with self.subTest(path=path, host=host):
                    url = f"/{path}?refresh=1"
                    expected = HEADER.replace(GUIDE, f"http://{host}/epg.xml".encode()) + BODY
                    status, headers, body = self.request(url, host)
                    self.assertEqual(status, 200)
                    self.assertEqual(body, expected)
                    self.assertEqual(int(headers["Content-Length"]), len(expected))
                    self.assertEqual(headers["Access-Control-Allow-Origin"], "*")
                    status, headers, body = self.request(url, host, "HEAD")
                    self.assertEqual(status, 200)
                    self.assertEqual(int(headers["Content-Length"]), len(expected))
                    self.assertEqual(body, b"")
            self.assertEqual(playlist.read_bytes(), HEADER + BODY)

    def test_dynamic_playlist_rejects_bad_and_duplicate_hosts(self):
        self.start_server(dynamic_epg=True)
        (self.root / "iptv.m3u").write_bytes(HEADER + BODY)
        for method in ("GET", "HEAD"):
            status, _, body = self.request("/iptv.m3u", 'trap"attr="injected', method)
            self.assertEqual(status, 400)
            self.assertNotIn(b"injected", body)
            self.assertEqual(self.request("/iptv.m3u", method=method, Host="two.example")[0], 400)

    @unittest.skipUnless(socket.has_ipv6, "IPv6 not supported")
    def test_ipv6_loopback_guide_link(self):
        try:
            with socket.socket(socket.AF_INET6) as probe:
                probe.bind(("::1", 0))
        except OSError:
            self.skipTest("IPv6 loopback unavailable")
        self.start_server(host="::1", dynamic_epg=True)
        (self.root / "iptv.m3u").write_bytes(HEADER + BODY)
        (self.root / "epg.xml").write_bytes(b"<tv/>")
        host = f"[::1]:{self.address[1]}"
        status, _, body = self.request("/iptv.m3u", host)
        self.assertEqual(status, 200)
        self.assertEqual(body, HEADER.replace(GUIDE, f"http://{host}/epg.xml".encode()) + BODY)
        self.assertEqual(self.request("/epg.xml", host)[2], b"<tv/>")

    def test_guide_rewrite_requires_explicit_opt_in(self):
        (self.root / "iptv.m3u").write_bytes(HEADER + BODY)
        for settings in ({}, {"dynamic_epg": False}, {"dynamic_epg": "false"}):
            with self.subTest(settings=settings):
                self.start_server(**settings)
                self.assertEqual(self.request("/iptv.m3u")[2], HEADER + BODY)

    def test_no_cache_for_new_and_legacy_subscriptions(self):
        (self.root / "countries").mkdir()
        paths = ("iptv.m3u", "iptv_working.m3u", "iptv_cn_hd.m3u", "iptv_cn_best.m3u",
                 "iptv_cn_4k_verified.m3u", "iptv_stable.m3u", "countries/XX.m3u", "iptv_adult.m3u")
        for path in paths:
            first = b"#EXTM3U\n" if path == "iptv_adult.m3u" else HEADER
            (self.root / path).write_bytes(first + BODY)
        for dynamic in (False, True):
            self.start_server(dynamic_epg=dynamic)
            for path in (*paths, "countries/XX%2em3u"):
                for method in ("GET", "HEAD"):
                    status, headers, _ = self.request(f"/{path}?t=1", method=method)
                    self.assertEqual(status, 200)
                    self.assertEqual(headers["Cache-Control"], "no-cache", (path, method, dynamic))

    def test_no_guide_and_static_files_are_untouched(self):
        self.start_server(dynamic_epg=True)
        for path, data in (("iptv_adult_working.m3u", b"#EXTM3U\n" + BODY), ("epg.xml", b"<tv/>"),
                           ("epg.xml.gz", b"\x1f\x8b\x00"), ("report.md", HEADER + BODY)):
            with self.subTest(path=path):
                (self.root / path).write_bytes(data)
                status, headers, body = self.request("/" + path)
                self.assertEqual(status, 200)
                self.assertEqual(body, data)
                self.assertEqual(headers["Cache-Control"], "no-cache")
                self.assertEqual(int(headers["Content-Length"]), len(data))
                self.assertEqual(self.request("/" + path, **{"If-Modified-Since": headers["Last-Modified"]})[0], 304)
        self.assertEqual(self.request("/missing.m3u")[0], 404)

    def test_dashboard_explains_selection_and_http_checks(self):
        self.start_server(dynamic_epg=True)
        (self.root / "stats.json").write_text('{"health":{"ok_pct":57.5}}', encoding="utf-8")
        status, headers, body = self.request("/index.html?fresh=1", "[::1]:8888")
        self.assertEqual(status, 200)
        self.assertEqual(headers["Cache-Control"], "no-cache")
        page = body.decode()
        for playlist, label in (("iptv_best", "综合优选"), ("iptv_cn_best", "综合优选"),
                                ("iptv_cn_backup", "备用"), ("iptv_cn_verified", "解码验证"),
                                ("iptv_cn_4k_verified", "解码验证"), ("iptv_stable", "多天样本"),
                                ("iptv_working", "HTTP 初检")):
            self.assertRegex(page, rf'href="/{playlist}\.m3u">[^<]*{label}')
        self.assertIn("http://[::1]:8888/epg.xml", page)
        self.assertIn("57.5%", page)
        self.assertIn("HTTP 初检通过率", page)
        for claim in ("源可用率", "已剔除失效源", "仅可用源"):
            self.assertNotIn(claim, page)
