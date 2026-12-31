#!/usr/bin/env python3
"""Async stream health check for every playlist URL."""
from __future__ import annotations

import argparse
import ipaddress
from urllib.parse import urljoin, urlsplit
import asyncio
import json
import sys
import time
from pathlib import Path

import aiohttp

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import DATA, UA, load_config, setup_logging  # noqa: E402


def public_host(host):
    if not host or host.lower().rstrip('.').endswith(('localhost', '.local')):
        return False
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return True  # DNS answers checked by PublicResolver when connecting.
    return ip.is_global and not ip.is_multicast


class PublicResolver(aiohttp.ThreadedResolver):
    async def resolve(self, *args, **kwargs):
        addresses = await super().resolve(*args, **kwargs)
        if not addresses or not all(public_host(x['host']) for x in addresses):
            raise OSError('non-public stream address')
        return addresses


def check_target(url):
    parsed = urlsplit(str(url))
    if parsed.scheme not in ('http', 'https') or parsed.username or not public_host(parsed.hostname):
        raise ValueError('non-public stream address')


async def check_redirect(session, context, params):
    headers = params.response.headers
    check_target(urljoin(str(params.response.url), headers.get('Location') or headers.get('URI') or ''))


def looks_bad(body: bytes, content_type: str, status: int) -> str:
    if status not in (200, 206):
        return f"http {status}"
    low = body[:512].lstrip().lower()
    if low.startswith(b"<!doctype html") or low.startswith(b"<html"):
        return "html page"
    ct = content_type.lower()
    is_hls = "mpegurl" in ct or low.startswith(b"#extm3u")
    if is_hls:
        if b"#EXTM3U" not in body[:4096]:
            return "invalid m3u8"
        return ""
    if not body:
        return "empty body"
    return ""


async def check_one(session, sem, url, cfg, ua_override, referer=""):
    async with sem:
        t0 = time.perf_counter()
        headers = {"User-Agent": ua_override or UA, "Accept": "*/*", "Range": "bytes=0-4095"}
        if referer:
            headers["Referer"] = referer
        try:
            check_target(url)
            async with session.get(url, headers=headers, ssl=False, allow_redirects=True,
                                   max_redirects=cfg.get("max_redirects", 4)) as r:
                body = await r.content.read(4096)
                ct = r.headers.get("Content-Type", "")
                err = looks_bad(body, ct, r.status)
                if err == "" and len(body) < cfg.get("min_bytes", 64) and "mpegurl" not in ct.lower():
                    err = "too small"
                return {
                    "ok": err == "",
                    "status": r.status,
                    "ms": int((time.perf_counter() - t0) * 1000),
                    "ct": ct[:60],
                    "final": str(r.url)[:200],
                    "err": err,
                    "ts": int(time.time()),
                }
        except asyncio.TimeoutError:
            return {"ok": False, "status": 0, "ms": int((time.perf_counter() - t0) * 1000),
                    "err": "timeout", "ts": int(time.time())}
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "status": 0, "ms": int((time.perf_counter() - t0) * 1000),
                    "err": type(e).__name__ + ": " + str(e)[:120], "ts": int(time.time())}


async def _run_pass(channels, cfg, concurrency, log, label="health"):
    hcfg = cfg.get("health", {})
    sem = asyncio.Semaphore(int(concurrency))
    timeout = aiohttp.ClientTimeout(
        total=float(hcfg.get("timeout", 8)),
        connect=float(hcfg.get("connect_timeout", 4)),
        sock_read=float(hcfg.get("timeout", 8)),
    )
    trace = aiohttp.TraceConfig()
    trace.on_request_redirect.append(check_redirect)
    connector = aiohttp.TCPConnector(limit=0, ssl=False, force_close=True, resolver=PublicResolver())
    results = {}
    t0 = time.time()
    total = len(channels)
    async with aiohttp.ClientSession(timeout=timeout, connector=connector, trace_configs=[trace], trust_env=False) as session:
        tasks = [asyncio.create_task(check_one(session, sem, c["url"], hcfg, c.get("user_agent") or "",
                                               c.get("referrer") or ""))
                 for c in channels]
        done = 0
        for fut in asyncio.as_completed(tasks):
            await fut
            done += 1
            if done % 1000 == 0:
                log.info("%s %d/%d (%.0fs)", label, done, total, time.time() - t0)
        vals = await asyncio.gather(*tasks)
    for c, res in zip(channels, vals):
        results[c["url"]] = res
    ok = sum(1 for v in results.values() if v["ok"])
    log.info("%s pass done: %d/%d ok (%.1f%%) in %.0fs", label, ok, total,
             100.0 * ok / max(total, 1), time.time() - t0)
    return results


async def run_checks(channels, cfg, log, existing=None):
    hcfg = cfg.get("health", {})
    conc = int(hcfg.get("concurrency", 60))
    max_age = float(hcfg.get("max_age_hours", 12)) * 3600
    now = time.time()
    results = dict(existing or {})
    # 已有且未过期的结果直接复用，只测新 URL / 过期结果
    to_check = [c for c in channels
                if c["url"] not in results or now - results[c["url"]].get("ts", 0) > max_age]
    log.info("health: %d urls, %d cached, %d to check", len(channels), len(channels) - len(to_check), len(to_check))
    if to_check:
        fresh = await _run_pass(to_check, cfg, conc, log, "health")
        results.update(fresh)
        # 高并发下偶尔会有连接超时（NAT/路由限制），对失败项低并发重试一次
        retry = []
        for c in to_check:
            r = results[c["url"]]
            if not r["ok"] and (r["err"] == "timeout" or r["err"].startswith("ClientConnector")):
                retry.append(c)
        if retry and hcfg.get("retry", True):
            log.info("retrying %d failed URLs at concurrency %d", len(retry), min(30, conc))
            again = await _run_pass(retry, cfg, min(30, conc), log, "retry")
            results.update(again)
    ok = sum(1 for v in results.values() if v["ok"])
    log.info("health total: %d/%d ok (%.1f%%)", ok, len(results), 100.0 * ok / max(len(results), 1))
    return results


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--channels", default=str(DATA / "channels.json"))
    ap.add_argument("--out", default=str(DATA / "health.json"))
    ap.add_argument("--limit", type=int, default=0)
    args = ap.parse_args(argv)
    cfg = load_config()
    log = setup_logging("health", cfg)
    channels = json.loads(Path(args.channels).read_text(encoding="utf-8"))
    if args.limit:
        channels = channels[: args.limit]
    results = asyncio.run(run_checks(channels, cfg, log))
    Path(args.out).write_text(json.dumps(results, ensure_ascii=False), encoding="utf-8")
    print(f"checked={len(results)} ok={sum(1 for v in results.values() if v['ok'])}")


if __name__ == "__main__":
    main()
