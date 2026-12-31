"""Local quality history. One observation per UTC day, no playback URLs in SQLite."""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import time
from collections import defaultdict
import sqlite3
from contextlib import closing

from probe import decode_one, measured_size

DAY = 86400


def history(path, health, decoded, now):
    # A failed HTTP check implies playback failed. A positive HTTP response alone
    # is not proof of successful playback, and never earns a stable day.
    first_day = int(now // DAY) - 6
    keys = {hashlib.sha256(u.encode()).hexdigest(): u for u in health}
    events = []
    for key, url in keys.items():
        h = health[url]
        for sample in ((h if not h.get('ok') else {}), decoded.get(url, {})):
            ts = int(sample.get('ts') or 0)
            if ts and first_day * DAY <= ts <= now:
                events.append((key, ts // DAY, ts, int(bool(sample.get('ok')))))
    with closing(sqlite3.connect(path, timeout=15)) as db, db:
        db.execute('''CREATE TABLE IF NOT EXISTS playback (
                      stream TEXT NOT NULL, day INTEGER, ts INTEGER, ok INTEGER,
                      PRIMARY KEY(stream, day)) WITHOUT ROWID''')
        db.execute('DELETE FROM playback WHERE day < ?', (first_day,))
        db.executemany('''INSERT INTO playback VALUES(?,?,?,?)
            ON CONFLICT(stream,day) DO UPDATE SET ts=excluded.ts, ok=excluded.ok
            WHERE excluded.ts > playback.ts''', events)
        stats = {url: {'days': 0, 'rate': .5} for url in keys.values()}
        for key, count, rate in db.execute('SELECT stream,count(*),avg(ok) FROM playback WHERE ts<=? GROUP BY stream', (now,)):
            if key in keys:
                stats[keys[key]] = {'days': count, 'rate': rate}
    return stats


def score(health, probe, decoded, hist):
    """0–100. Unknown first frame or continuity gets neutral, not a fabricated pass."""
    passed = decoded.get('ok', False)
    rate = hist.get('rate', .5)
    if passed:
        speed = 1 / (1 + decoded['first_ms'] / 3000)
        video_ms = decoded['span'] * 1000
        continuity = min(1, video_ms / max(1, decoded['ms'] - decoded['first_ms']))
    else:
        speed = .5 / (1 + health.get('ms', 8000) / 1000)
        continuity = .5
    size = decoded if passed and decoded.get('height') else probe
    rank = measured_size(size)[1]
    resolution = min(rank / 1440, 1)
    av = (.5 if probe.get('audio') else 0) + .5 * min(probe.get('bitrate', 0) / 4000000, 1)
    return round(35 * rate + 20 * speed + 20 * continuity + 15 * resolution + 10 * av, 3)

def recent(data, now, hours):
    return {u: r for u, r in data.items() if 0 <= now - r.get('ts', 0) < hours * 3600}


def ranked(rows, health, probe, decoded, hist):
    groups = defaultdict(list)
    for row in rows:
        u = row['url']
        p, d = probe.get(u, {}), decoded.get(u, {})
        if not health.get(u, {}).get('ok') or p.get('err') == 'audio_only':
            continue
        if d and not d.get('ok'):
            continue
        if 'group' in row and not measured_size(p)[1]:
            continue
        item = dict(row, score=score(health[u], p, d, hist.get(u, {})), verified=bool(d.get('ok')))
        if item['verified']:
            item['res'], item['rank'] = measured_size(d)
        groups[row['id']].append(item)
    for key in sorted(groups):
        yield sorted(groups[key], key=lambda e: (not e['verified'], -e['score'], e['url']))


def select(rows, health, probe, hist, limit):
    # Reserve a second route for core stations; then spread the rest over other IDs.
    choices = []
    for group in ranked(rows, health, probe, {}, hist):
        for depth, row in enumerate(group):
            u = row['url']
            tier = {'央视频道': 0, '卫视频道': 1, '港澳台': 2, '地方频道': 3}.get(row.get('group'), 4)
            core = tier <= 1 and depth < 2
            priority = (measured_size(probe.get(u))[1] < 2160, not core, depth, tier, -row['score'], u)
            choices.append((priority, row))
    return [row for _, row in sorted(choices, key=lambda x: x[0])[:max(0, limit)]]


def playlists(rows, health, probe, decoded, hist, min_days=3, min_rate=.8):
    result = {k: [] for k in ('iptv_best', 'iptv_cn_best', 'iptv_cn_backup',
                              'iptv_cn_verified', 'iptv_cn_4k_verified', 'iptv_stable')}
    for group in ranked(rows, health, probe, decoded, hist):
        result['iptv_best'].append(group[0])
        stable = [e for e in group if e['verified'] and hist[e['url']]['days'] >= min_days
                  and hist[e['url']]['rate'] >= min_rate]
        result['iptv_stable'].extend(stable[:1])
        cn = [e for e in group if 'group' in e]
        result['iptv_cn_best'].extend(cn[:1])
        for index, e in enumerate(cn[:2]):
            label = '主' if not index else '备'
            result['iptv_cn_backup'].append(dict(e, group=cn[0]['group'], order=index,
                                                 name=f"{e['name']} [{label}]"))
        verified = [e for e in cn if e['verified']]
        result['iptv_cn_verified'].extend(verified)
        result['iptv_cn_4k_verified'].extend(e for e in verified if e['rank'] >= 2160
                                              and measured_size(probe.get(e['url']))[1] >= 2160)
    return result

async def sample(candidates, cache, cfg, path):
    log = logging.getLogger('build')
    sem = asyncio.Semaphore(max(1, int(cfg.get('concurrency', 4))))
    seconds = max(2, int(cfg.get('sample_seconds', 4)))
    timeout = max(seconds + 1, int(cfg.get('timeout', 18)))

    async def one(row):
        async with sem:
            return row['url'], await decode_one(row, seconds, timeout)

    def save():
        tmp = path.with_suffix('.json.tmp')
        tmp.write_text(json.dumps(cache, ensure_ascii=False), encoding='utf-8')
        tmp.replace(path)

    tasks = [asyncio.create_task(one(c)) for c in candidates if c['url'] not in cache]
    for n, job in enumerate(asyncio.as_completed(tasks), 1):
        url, result = await job
        cache[url] = result
        if n % 25 == 0:
            save()
            log.info('decoded checks %d/%d', n, len(tasks))
    save()


def evaluate(data, rows, health, probe, cfg, skip=False):
    path = data / 'decode.json'
    db = data / 'quality.sqlite3'
    now = int(time.time())
    cached = json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}
    cache = {u: d for u, d in recent(cached, now, cfg.get('max_age_hours', 12)).items()
             if health.get(u, {}).get('ok')}
    hist = history(db, health, cache, now)
    if not skip and cfg.get('enabled', True):
        candidates = select(rows, health, probe, hist, int(cfg.get('limit', 320)))
        asyncio.run(sample(candidates, cache, cfg, path))
        hist = history(db, health, cache, int(time.time()))
    plans = playlists(rows, health, probe, cache, hist, int(cfg.get('min_days', 3)),
                      float(cfg.get('min_rate', .8)))
    stats = {'sampled': len(cache), 'decoded': sum(d.get('ok', False) for d in cache.values()),
             'max_days': max((v['days'] for v in hist.values()), default=0),
             'entries': {k: len(v) for k, v in plans.items()}}
    return plans, stats