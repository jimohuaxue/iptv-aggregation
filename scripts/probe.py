#!/usr/bin/env python3
"""ffprobe real resolution of working Chinese streams (for 4K/1080p ranking)."""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import DATA, load_config, setup_logging  # noqa: E402


def res_label(h: int) -> str:
    if h >= 2000:
        return "4K"
    if h >= 1400:
        return "1440p"
    if h >= 1000:
        return "1080p"
    if h >= 700:
        return "720p"
    if h >= 560:
        return "576p"
    if h >= 460:
        return "480p"
    return f"{h}p"


async def probe_one(url: str, timeout: int):
    t0 = time.perf_counter()
    cmd = [
        "ffprobe", "-v", "error",
        "-show_entries", "stream=codec_type,width,height,codec_name",
        "-of", "json", "-rw_timeout", str(int(timeout * 1_000_000)), "-i", url,
    ]
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
        out, _ = await asyncio.wait_for(proc.communicate(), timeout=timeout + 5)
        data = json.loads((out or b"{}").decode("utf-8", "replace") or "{}")
        streams = data.get("streams") or []
        if not streams:
            return {"ok": False, "err": "no_stream", "ms": int((time.perf_counter() - t0) * 1000)}
        vids = [s for s in streams if s.get("codec_type") == "video"]
        if not vids:
            return {"ok": False, "err": "audio_only", "ms": int((time.perf_counter() - t0) * 1000)}
        s = vids[0]
        w, h = int(s.get("width") or 0), int(s.get("height") or 0)
        return {"ok": w > 0 and h > 0, "width": w, "height": h,
                "vcodec": s.get("codec_name", ""), "res": res_label(h) if h else "",
                "ms": int((time.perf_counter() - t0) * 1000)}
    except asyncio.TimeoutError:
        try:
            proc.kill()
        except Exception:  # noqa: BLE001
            pass
        return {"ok": False, "err": "timeout", "ms": int((time.perf_counter() - t0) * 1000)}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "err": str(e)[:120], "ms": int((time.perf_counter() - t0) * 1000)}


async def probe_urls(urls, concurrency: int, timeout: int, log, label="probe", on_result=None):
    sem = asyncio.Semaphore(concurrency)
    results = {}
    t0 = time.time()

    async def one(u):
        async with sem:
            return u, await probe_one(u, timeout)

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
    # 已探测过的跳过（失败结果 24h 后重试；timeout / no_stream 可重试一次）
    now = time.time()
    for u, v in prev.items():
        if v.get("err") == "no video stream":
            v["err"] = "no_stream"
    todo = [u for u in urls
            if u not in prev
            or (not prev[u].get("ok") and (now - prev[u].get("ts", 0) > 86400
                                           or (prev[u].get("err") in ("timeout", "no_stream") and not prev[u].get("retried"))))]
    if not todo:
        return prev
    done_n = [0]

    def _on_result(u, r):
        r["ts"] = int(now)
        prev[u] = r
        done_n[0] += 1
        if done_n[0] % 200 == 0:
            p.write_text(json.dumps(prev, ensure_ascii=False), encoding="utf-8")

    asyncio.run(probe_urls(todo, int(pcfg.get("concurrency", 32)), int(pcfg.get("timeout", 8)),
                           log, on_result=_on_result))
    # 超时的流再用更长超时重试一次（慢启动的 tsfile 源很多）
    rt = int(pcfg.get("retry_timeout", 15))
    if rt > int(pcfg.get("timeout", 6)):
        retry = [u for u in todo if prev.get(u, {}).get("err") in ("timeout", "no_stream")]
        if retry:
            log.info("probe retry: %d timeouts with %ds timeout", len(retry), rt)
            asyncio.run(probe_urls(retry, int(pcfg.get("concurrency", 64)), rt,
                                   log, label="probe-retry", on_result=_on_result))
            for u in retry:
                prev[u]["retried"] = 1
    p.write_text(json.dumps(prev, ensure_ascii=False), encoding="utf-8")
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
    prev.update(res)
    p.write_text(json.dumps(prev, ensure_ascii=False), encoding="utf-8")
    from collections import Counter
    print("probed", len(res), Counter(r.get("res", "fail") for r in res.values()).most_common())


if __name__ == "__main__":
    main()
