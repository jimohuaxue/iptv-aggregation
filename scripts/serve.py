#!/usr/bin/env python3
"""Serve output/ over HTTP with a small dashboard (M3U + EPG endpoints)."""
from __future__ import annotations

import argparse
import html
import json
import os
import re
import socket
import sys
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
from ipaddress import IPv4Address, IPv6Address
from pathlib import Path
from string import Template

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import OUTPUT, load_config, setup_logging  # noqa: E402

DASHBOARD = """<!DOCTYPE html>
<html lang="zh"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>IPTV 聚合服务</title>
<style>
:root{color-scheme:dark}
body{margin:0;font-family:system-ui,-apple-system,"Noto Sans SC",sans-serif;background:#0e1116;color:#e6edf3}
.wrap{max-width:980px;margin:0 auto;padding:28px 20px 60px}
h1{font-size:26px;margin:0 0 4px}
.sub{color:#8b949e;margin-bottom:22px;font-size:14px}
.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:12px;margin-bottom:26px}
.card{background:#161b22;border:1px solid #30363d;border-radius:10px;padding:14px}
.card .n{font-size:24px;font-weight:700;color:#58a6ff}
.card .l{font-size:12px;color:#8b949e;margin-top:2px}
.links{display:flex;flex-wrap:wrap;gap:10px;margin-bottom:28px}
.links a{background:#1f6feb;color:#fff;text-decoration:none;padding:9px 14px;border-radius:8px;font-size:14px}
.links a.alt{background:#238636}
.links a.ghost{background:#21262d;border:1px solid #30363d}
table{width:100%;border-collapse:collapse;font-size:14px}
th,td{padding:7px 10px;border-bottom:1px solid #21262d;text-align:left}
th{color:#8b949e;font-weight:600}
td.r{text-align:right;font-variant-numeric:tabular-nums}
.note{color:#8b949e;font-size:13px;line-height:1.7;margin-top:26px}
code{background:#161b22;border:1px solid #30363d;padding:1px 6px;border-radius:5px;font-size:12.5px}
</style></head><body><div class="wrap">
<h1>📺 IPTV 聚合服务</h1>
<div class="sub">全球公开 IPTV 频道 + XMLTV 节目单 · 生成于 ${generated}</div>
<div class="cards">
  <div class="card"><div class="n">${entries}</div><div class="l">频道条目</div></div>
  <div class="card"><div class="n">${unique}</div><div class="l">去重频道</div></div>
  <div class="card"><div class="n">${countries}</div><div class="l">国家 / 地区</div></div>
  <div class="card"><div class="n">${epg_cov}%</div><div class="l">EPG 覆盖率</div></div>
  <div class="card"><div class="n">${epg_prog}</div><div class="l">节目条数</div></div>
  <div class="card"><div class="n">${ok_pct}%</div><div class="l">源 HTTP 初检通过率</div></div>
  <div class="card"><div class="n">${cn_working}</div><div class="l">中文频道（含港澳台，HTTP 初检通过）</div></div>
  <div class="card"><div class="n">${adult_entries}</div><div class="l">成人频道（单独列表，HTTP 初检通过）</div></div>
</div>
<h3>精选订阅</h3>
<div class="links">
  <a class="alt" href="/iptv_best.m3u">iptv_best.m3u（全球综合优选）</a>
  <a class="alt" href="/iptv_cn_best.m3u">iptv_cn_best.m3u（中文综合优选）</a>
  <a href="/iptv_cn_backup.m3u">iptv_cn_backup.m3u（中文备用源）</a>
  <a href="/iptv_cn_verified.m3u">iptv_cn_verified.m3u（中文·解码验证）</a>
  <a href="/iptv_cn_4k_verified.m3u">iptv_cn_4k_verified.m3u（中文 4K·解码验证）</a>
  <a class="ghost" href="/iptv_stable.m3u">iptv_stable.m3u（稳定源，需多天样本）</a>
</div>
<h3>其他订阅、节目单与报告</h3>
<div class="links">
  <a href="/iptv.m3u">iptv.m3u（全量）</a>
  <a class="alt" href="/iptv_working.m3u">iptv_working.m3u（HTTP 初检通过）</a>
  <a class="alt" href="/iptv_cn.m3u">iptv_cn.m3u（中文·多分辨率）</a>
  <a class="ghost" href="/iptv_cn_hd.m3u">iptv_cn_hd.m3u（中文 720p+）</a>
  <a class="ghost" href="/iptv_cn_1080p.m3u">iptv_cn_1080p.m3u（中文 1080p+）</a>
  <a class="ghost" href="/iptv_cn_4k.m3u">iptv_cn_4k.m3u（中文 4K/8K）</a>
  <a class="ghost" href="/countries/">countries/（按国家分块）</a>
  <a class="ghost" href="/epg.xml">epg.xml</a>
  <a class="ghost" href="/epg.xml.gz">epg.xml.gz</a>
  <a class="ghost" href="/iptv_adult.m3u">iptv_adult.m3u（🔞 全量）</a>
  <a class="ghost" href="/iptv_adult_working.m3u">iptv_adult_working.m3u（🔞 HTTP 初检通过）</a>
  <a class="ghost" href="/stats.json">stats.json</a>
  <a class="ghost" href="/report.md">report.md</a>
</div>
<h3>频道最多的国家 / 地区</h3>
<table><thead><tr><th>国家 / 地区</th><th class="r">条目</th><th class="r">频道</th><th class="r">有 EPG</th><th class="r">HTTP 初检通过频道</th></tr></thead>
<tbody>${rows}</tbody></table>
<div class="note">
在 TiviMate / OTT Navigator / Kodi / VLC / mpv 里添加播放列表：<br>
<code>${base}/iptv_best.m3u</code>（全球综合优选）或 <code>${base}/iptv_cn_best.m3u</code>（中文综合优选）<br>
HTTP 初检只检查源能否响应，不保证能播放。需要确认视频能解码时，请选 verified 列表。<br>
主列表已通过 <code>url-tvg</code> 指定节目单；如需手动填写：<code>${base}/epg.xml</code><br>
🔞 成人/情色频道在单独的 <code>iptv_adult.m3u</code> / <code>iptv_adult_working.m3u</code>，不混入主列表。
</div>
</div></body></html>
"""


def valid_host(host: str) -> bool:
    """Accept only a DNS name, IPv4 or bracketed IPv6, with an optional port."""
    match = re.fullmatch(r"(\[[0-9a-fA-F:.]+\]|[a-zA-Z0-9.-]{1,254})(?::([0-9]{1,5}))?", host)
    if not match:
        return False
    name, port = match.groups()
    if port and not 1 <= int(port) <= 65535:
        return False
    try:
        if name.startswith("["):
            IPv6Address(name[1:-1])
        elif re.fullmatch(r"[0-9.]+", name):
            IPv4Address(name)
        else:
            name = name.removesuffix(".")
            return len(name) <= 253 and all(
                re.fullmatch(r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?", label)
                for label in name.split(".")
            )
    except ValueError:
        return False
    return True


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(OUTPUT), **kwargs)

    def end_headers(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        path = getattr(self, "path", "").split("?", 1)[0]
        if (getattr(self, "is_playlist", False)
                or path in ("/epg.xml", "/epg.xml.gz", "/stats.json", "/report.md", "/", "/index.html")):
            self.send_header("Cache-Control", "no-cache")
        super().end_headers()

    def send_head(self):
        dashboard = self.path.split("?", 1)[0] in ("/", "/index.html")
        path = self.translate_path(self.path)
        self.is_playlist = path.lower().endswith(".m3u")
        dynamic = self.is_playlist and getattr(self.server, "dynamic_epg", False)
        if not dashboard and not dynamic:
            return super().send_head()
        hosts = self.headers.get_all("Host", [])
        if len(hosts) != 1 or not valid_host(hosts[0]):
            self.send_error(400, "Invalid Host")
            return
        base = f"http://{hosts[0]}"
        if dashboard:
            return self.send_dashboard(base)
        return self.send_playlist(path, base)

    def send_playlist(self, path, base):
        try:
            playlist = open(path, "rb")
        except (OSError, ValueError):
            self.send_error(404, "File not found")
            return
        with playlist:
            first = playlist.readline()
            if not first.removeprefix(b"\xef\xbb\xbf").startswith(b"#EXTM3U"):
                return super().send_head()
            url = f"{base}/epg.xml".encode("ascii")
            header, count = re.subn(
                rb'(\s(?:url-tvg|x-tvg-url)\s*=\s*")[^"]*"', rb'\g<1>' + url + b'"', first, flags=re.I
            )
            if not count:
                return super().send_head()
            # Stream the unchanged body from the same file, even during an atomic rebuild.
            size = os.fstat(playlist.fileno()).st_size - len(first) + len(header)
            self.send_response(200)
            self.send_header("Content-Type", self.guess_type(path))
            self.send_header("Content-Length", str(size))
            self.end_headers()
            if self.command == "GET":
                self.wfile.write(header)
                self.copyfile(playlist, self.wfile)

    def send_dashboard(self, base):
        try:
            stats = json.loads((OUTPUT / "stats.json").read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            stats = {}
        rows = []
        for r in stats.get("countries_top", [])[:25]:
            rows.append(
                "<tr><td>{}</td><td class=r>{}</td><td class=r>{}</td><td class=r>{}</td><td class=r>{}</td></tr>".format(
                    html.escape(str(r["country"])), r["entries"], r["channels"], r["epg_channels"], r["working_channels"]))
        e = stats.get("epg", {})
        h = stats.get("health", {})
        ad = stats.get("adult") or {}
        cn = stats.get("cn") or {}
        page = Template(DASHBOARD).safe_substitute(
            generated=html.escape(str(stats.get("generated_at", "-"))),
            entries=stats.get("entries", 0), unique=stats.get("unique_channels", 0),
            countries=stats.get("countries", 0),
            epg_cov=e.get("coverage_pct", 0), epg_prog=e.get("programmes", 0),
            ok_pct=h.get("ok_pct", 0), rows="".join(rows), base=html.escape(base),
            adult_entries=ad.get("working_channels", 0),
            cn_working=cn.get("working_channels", 0),
        ).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(page)))
        self.end_headers()
        return BytesIO(page)


class IPv6HTTPServer(ThreadingHTTPServer):
    address_family = socket.AF_INET6


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--host", default=None)
    ap.add_argument("--port", type=int, default=None)
    args = ap.parse_args(argv)
    cfg = load_config()
    log = setup_logging("serve", cfg)
    host = args.host or cfg["serve"]["host"]
    port = args.port or int(cfg["serve"]["port"])
    OUTPUT.mkdir(parents=True, exist_ok=True)
    server_cls = IPv6HTTPServer if ":" in host else ThreadingHTTPServer
    httpd = server_cls((host, port), Handler)
    httpd.dynamic_epg = cfg["serve"].get("dynamic_epg") is True
    authority = f"[{host}]" if ":" in host else host
    url = f"http://{authority}:{httpd.server_port}/"
    log.info("serving %s on %s", OUTPUT, url)
    print(f"serving {OUTPUT} on {url}", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
