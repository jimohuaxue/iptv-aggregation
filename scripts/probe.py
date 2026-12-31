#!/usr/bin/env python3
"""ffprobe real resolution of working Chinese streams (for 4K/1080p ranking)."""
from __future__ import annotations

import argparse
import ipaddress
import re
import socket
from urllib.parse import urlsplit
import asyncio
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import DATA, load_config, setup_logging  # noqa: E402


def measured_size(p):
    """Only video measurements qualify; names/approximate heights never promote a tier."""
    if not p or not p.get("ok"):
        return "", 0
    w, h = int(p.get("width") or 0), int(p.get("height") or 0)
    if min(w, h) <= 0:
        return "", 0
    if w >= 7680 and h >= 4320:
        return "8K", 4320
    if w >= 3840 and h >= 2160:
        return "4K", 2160
    # Vertical video is not UHD TV.
    return f"{h}p", min(h, 2159) if w >= h else min(w, 719)


def media_args(channel):
    args = ["-protocol_whitelist", "http,https,tcp,tls,crypto"]
    for key, flag in (("user_agent", "-user_agent"), ("referrer", "-referer")):
        value = (channel or {}).get(key)
        if value and not any(ord(c) < 32 for c in value):
            args.extend([flag, value])
    return args


from media_env import direct_env


async def public_input(url):
    try:
        target = urlsplit(url)
        if target.scheme not in ('http', 'https') or not target.hostname or target.username:
            return False
        addrs = await asyncio.wait_for(asyncio.get_running_loop().getaddrinfo(
            target.hostname, target.port or 80, type=socket.SOCK_STREAM), timeout=4)
        ips = [ipaddress.ip_address(addr[4][0]) for addr in addrs]
        return bool(ips) and all(ip.is_global and not ip.is_multicast for ip in ips)
    except (ValueError, OSError, asyncio.TimeoutError):
        return False


_FRAME = re.compile(rb'Parsed_showinfo.*?\bn:\s*(\d+).*?pts_time:\s*(\S+).*?\bs:(\d+)x(\d+)')


async def decode_frames(inputs, seconds, timeout):
    """Read decoder output, not the manifest. Do not store or play any media."""
    start = time.monotonic()
    cmd = ['ffmpeg', '-nostdin', '-hide_banner', '-nostats', '-loglevel', 'info',
           '-threads', '2', *inputs, '-map', '0:V:0', '-an', '-sn', '-dn', '-t', str(seconds),
           '-filter_threads', '1', '-vf', 'setpts=PTS-STARTPTS,showinfo=checksum=0', '-f', 'null', '-']
    proc = await asyncio.create_subprocess_exec(*cmd, stdout=asyncio.subprocess.DEVNULL,
                                                stderr=asyncio.subprocess.PIPE, env=direct_env())
    result = {'ok': False, 'err': 'no_frame', 'span': 0.0}

    async def consume():
        first = last = None
        frames = 0
        gap = 0.0
        async for line in proc.stderr:
            m = _FRAME.search(line)
            if not m:
                continue
            try:
                pts = float(m[2])
            except ValueError:
                continue
            if first is None:
                first = last = pts
                result.update(first_ms=max(1, round((time.monotonic()-start)*1000)),
                              width=int(m[3]), height=int(m[4]), err='short_video')
            gap = max(gap, pts-last)
            last = pts
            frames += 1
            result['span'] = round(pts-first, 3)
        code = await proc.wait()
        if not code and frames >= 4 and gap <= 1 and seconds * .75 <= result['span'] <= seconds + 1:
            result.update(ok=True, err='')

    try:
        await asyncio.wait_for(consume(), timeout=timeout)
    except asyncio.TimeoutError:
        result['err'] = 'timeout'
    except ValueError:
        result['err'] = 'invalid_media'
    finally:
        if proc.returncode is None:
            try:
                proc.kill()
            except ProcessLookupError:
                pass
            await proc.communicate()
    result.update(ts=int(time.time()), ms=round((time.monotonic()-start)*1000))
    return result


async def decode_one(channel, seconds, timeout):
    if not await public_input(channel['url']):
        return dict(ok=False, err='non_public', ts=int(time.time()))
    inputs = [*media_args(channel), '-rw_timeout', str(int(timeout * 1_000_000)), '-i', channel['url']]
    return await decode_frames(inputs, seconds, timeout)


async def probe_one(url: str, timeout: int, channel=None):
    if not await public_input(url):
        return {"ok": False, "err": "non_public", "ms": 0}
    t0 = time.perf_counter()
    cmd = [
        "ffprobe", "-v", "error",
        *media_args(channel), "-show_entries", "stream=codec_type,width,height,codec_name,bit_rate:stream_disposition=attached_pic",
        "-of", "json", "-rw_timeout", str(int(timeout * 1_000_000)), "-i", url,
    ]
    env = direct_env()  # A guard startup failure must abort, not poison the probe cache.
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd, env=env, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
        out, _ = await asyncio.wait_for(proc.communicate(), timeout=timeout + 5)
        data = json.loads((out or b"{}").decode("utf-8", "replace") or "{}")
        streams = data.get("streams") or []
        if not streams:
            return {"ok": False, "err": "no_stream", "ms": int((time.perf_counter() - t0) * 1000)}
        vids = [s for s in streams if s.get("codec_type") == "video"
                and not s.get("disposition", {}).get("attached_pic")]
        if not vids:
            return {"ok": False, "err": "audio_only", "ms": int((time.perf_counter() - t0) * 1000)}
        s = vids[0]
        w, h = int(s.get("width") or 0), int(s.get("height") or 0)
        return {"ok": w > 0 and h > 0, "width": w, "height": h,
                "vcodec": s.get("codec_name", ""), "audio": any(x.get("codec_type") == "audio" for x in streams),
                "bitrate": int(s.get("bit_rate") or 0),
                "res": measured_size(dict(ok=True, width=w, height=h))[0],
                "ms": int((time.perf_counter() - t0) * 1000)}
    except asyncio.TimeoutError:
        try:
            if proc.returncode is None:
                proc.kill()
            await proc.communicate()
        except Exception:  # noqa: BLE001
            pass
        return {"ok": False, "err": "timeout", "ms": int((time.perf_counter() - t0) * 1000)}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "err": str(e)[:120], "ms": int((time.perf_counter() - t0) * 1000)}


async def probe_urls(urls, concurrency: int, timeout: int, log, label="probe", on_result=None, channels=None):
    sem = asyncio.Semaphore(concurrency)
    results = {}
    t0 = time.time()

    async def one(u):
        async with sem:
            return u, await probe_one(u, timeout, (channels or {}).get(u))

    tasks = [asyncio.create_task(one(u)) for u in urls]
    done = 0
    for fut in asyncio.as_completed(tasks):
        u, r = await fut
        results[u] = r
        if on_result:
            on_result(u, r)
        done += 1
        if done % 200 == 0:
            log.info("%s %d/%d (%.0fs)", label, done, len(urls), time.time() - t0)
    ok = sum(1 for r in results.values() if r.get("ok"))
    log.info("%s done: %d/%d ok (%.0fs)", label, ok, len(urls), time.time() - t0)
    return results


def probe_cn(cfg, channels, health, log, skip: bool = False) -> dict:
    pcfg = cfg.get("probe", {})
    p = DATA / "probe.json"
    prev = {}
    if p.exists():
        try:
            prev = json.loads(p.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            prev = {}
    if not pcfg.get("enabled", True) or skip:
        return prev
    ok_urls = {u for u, r in (health or {}).items() if r.get("ok")}
    urls = sorted({c["url"] for c in channels
                   if c.get("country_code") in ("CN", "HK", "MO", "TW")
                   and (not pcfg.get("only_ok", True) or c["url"] in ok_urls)})
    now = time.time()
    by_url = {c["url"]: c for c in channels}
    ttl = float(pcfg.get("max_age_hours", 24)) * 3600
    failed_ttl = float(pcfg.get("failure_age_hours", 12)) * 3600
    prev = {u: v for u, v in prev.items() if u in by_url}
    todo = [u for u in urls if u not in prev or
            now - prev[u].get("ts", 0) >= (ttl if prev[u].get("ok") else failed_ttl)]

    def save():
        tmp = p.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(prev, ensure_ascii=False), encoding="utf-8")
        tmp.replace(p)

    if not todo:
        save()
        return prev
    done_n = [0]

    def _on_result(u, r):
        r["ts"] = int(time.time())
        prev[u] = r
        done_n[0] += 1
        if done_n[0] % 200 == 0:
            save()

    asyncio.run(probe_urls(todo, int(pcfg.get("concurrency", 32)), int(pcfg.get("timeout", 8)),
                           log, on_result=_on_result, channels=by_url))
    # 超时的流再用更长超时重试一次（慢启动的 tsfile 源很多）
    rt = int(pcfg.get("retry_timeout", 15))
    if rt > int(pcfg.get("timeout", 6)):
        retry = [u for u in todo if prev.get(u, {}).get("err") in ("timeout", "no_stream")]
        if retry:
            log.info("probe retry: %d timeouts with %ds timeout", len(retry), rt)
            asyncio.run(probe_urls(retry, int(pcfg.get("concurrency", 64)), rt,
                                   log, label="probe-retry", on_result=_on_result, channels=by_url))
            for u in retry:
                prev[u]["retried"] = 1
    save()
    return prev


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--all", action="store_true", help="probe every channel, not just CN")
    args = ap.parse_args(argv)
    cfg = load_config()
    log = setup_logging("probe", cfg)
    channels = json.loads((DATA / "channels.json").read_text(encoding="utf-8"))
    health = json.loads((DATA / "health.json").read_text(encoding="utf-8")) if (DATA / "health.json").exists() else {}
    ok_urls = {u for u, r in health.items() if r.get("ok")}
    urls = sorted({c["url"] for c in channels
                   if (args.all or c.get("country_code") in ("CN", "HK", "MO", "TW")) and (not health or c["url"] in ok_urls)})
    res = asyncio.run(probe_urls(urls, int(cfg.get("probe", {}).get("concurrency", 16)),
                                 int(cfg.get("probe", {}).get("timeout", 15)), log))
    p = DATA / "probe.json"
    prev = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    for sample in res.values():
        sample["ts"] = int(time.time())
    prev.update(res)
    p.write_text(json.dumps(prev, ensure_ascii=False), encoding="utf-8")
    from collections import Counter
    print("probed", len(res), Counter(r.get("res", "fail") for r in res.values()).most_common())


if __name__ == "__main__":
    main()
