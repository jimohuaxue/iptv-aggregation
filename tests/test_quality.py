import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import build

DAY = 86400
NOW = 100 * DAY + 500


class Quality(unittest.TestCase):
    def test_distinct_dates_and_expiry(self):
        self.assertTrue(hasattr(build, 'quality'))
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / 'history.db'
            u = 'https://example.org/a?signed=private'
            def record(ts, ok=True):
                return build.quality.history(db, {u: dict(ts=ts, ok=True)},
                                             {u: dict(ts=ts, ok=ok)}, NOW)[u]
            self.assertEqual(record(NOW - 9*DAY)['days'], 0)
            self.assertEqual(record(NOW - DAY)['days'], 1)
            self.assertEqual(record(NOW - DAY)['days'], 1)
            self.assertEqual(record(NOW - 5, False)['days'], 2)
            self.assertEqual(record(NOW - 6)['rate'], 0.5)
            self.assertEqual(record(NOW)['rate'], 1)
            self.assertEqual(record(NOW - 2*DAY)['days'], 3)
            self.assertNotIn(b'signed=private', db.read_bytes())

    def test_quality_order_and_gate(self):
        self.assertTrue(hasattr(build, 'quality'))
        score = build.quality.score
        p = dict(ok=True, height=1080, width=1920, audio=True, bitrate=4000000)
        h = dict(ok=True, ms=10)
        d = dict(ok=True, first_ms=500, span=4, ms=4400)
        hist = dict(rate=1, days=4)
        best = score(h, p, d, hist)
        self.assertGreater(best, score(h, p, dict(d, first_ms=5000), hist))
        self.assertGreater(best, score(h, dict(p, audio=False), d, hist))
        self.assertGreater(best, score(h, p, d, dict(hist, rate=.2)))
        self.assertGreater(best, score(h, p, dict(d, ms=20000), hist))
        self.assertGreater(best, score(h, dict(p, height=576), d, hist))
        self.assertGreater(best, score(h, dict(p, bitrate=100000), d, hist))
    def test_selection_and_shortlists(self):
        self.assertTrue(hasattr(build.quality, 'select'))
        rows = [dict(id='local', url='u', group='地方频道'), dict(id='cctv', url='b', group='央视频道'),
                dict(id='cctv', url='a', group='央视频道'), dict(id='cctv', url='c', group='央视频道'),
                dict(id='bad', url='bad', group='卫视频道'), dict(id='other', url='x')]
        for r in rows:
            r["name"] = r["id"]
        health = {r['url']: dict(ms=20, ok=True) for r in rows}
        probe = {u: dict(ok=True, height=1080, width=1920, audio=True) for u in 'abc'}
        probe['u'] = dict(ok=True, height=2160, width=3840)
        hist = {u: dict(days=1, rate=1) for u in health}
        hist['b']['days'] = 4
        picks = build.quality.select(rows, health, probe, hist, 2)
        self.assertEqual([r['url'] for r in picks], ['u', 'a'])
        passed = dict(ok=True, span=4, ms=5000, first_ms=1100, width=1920, height=1080)
        dec = {'a': dict(ok=False), 'b': passed, 'u': passed}
        plans = build.quality.playlists(rows, health, probe, dec, hist)
        urls = {k: [r['url'] for r in v] for k, v in plans.items()}
        self.assertEqual(set(urls['iptv_best']), {'x', 'b', 'u'})
        self.assertEqual(set(urls['iptv_cn_best']), {'b', 'u'})
        self.assertEqual([x for x in urls['iptv_cn_backup'] if x in 'abc'], ['b', 'c'])
        self.assertEqual(set(urls['iptv_cn_verified']), {'b','u'})
        self.assertFalse(urls['iptv_cn_4k_verified'])  # ffprobe UHD, decoded only HD
        self.assertEqual(urls['iptv_stable'], ['b'])
        self.assertEqual(plans, build.quality.playlists(rows[::-1], health, probe, dec, hist))

    def test_cache_expiry_and_failed_refresh(self):
        self.assertTrue(hasattr(build.quality, 'recent'))
        data = {'a': dict(ts=NOW, ok=False), 'b': dict(ts=NOW-DAY, ok=True), 'c': dict(ts=NOW+100)}
        self.assertEqual(set(build.quality.recent(data, NOW, 12)), {'a'})
    def test_sampling_reuses_results_and_keeps_cold_start_honest(self):
        self.assertTrue(hasattr(build.quality, 'evaluate'))
        import time
        from unittest.mock import patch
        now = int(time.time())
        rows = [dict(id='ch', name='Station', url=u, group='地方频道') for u in ['u','v']]
        health = {u: dict(ok=True, ts=now, ms=30) for u in 'uv'}
        probe = {u: dict(ok=True, width=1920, height=1080, ts=now) for u in 'uv'}
        success = dict(ok=True, ts=now, width=1920, height=1080, ms=1000, span=3.5, first_ms=300)
        with tempfile.TemporaryDirectory() as tmp, patch.object(build.quality, 'decode_one',
                side_effect=[dict(ok=False, ts=now), success]) as decode:
            def go():
                return build.quality.evaluate(Path(tmp), rows, health, probe, {'limit': 2, 'concurrency': 1})
            plans, stats = go()
            self.assertEqual([r['url'] for r in plans['iptv_cn_best']], ['v'])
            self.assertEqual(stats['decoded'], 1)
            self.assertFalse(plans['iptv_stable'])
            self.assertEqual(go()[0], plans)
            self.assertEqual(decode.await_count, 2)
    def test_core_can_try_a_backup_after_failed_first_choice(self):
        rows = [dict(id='station', name='Station', group='央视频道', url=u) for u in ('a','b')]
        rows.extend(dict(id=i, name=i, group='地方频道', url=i) for i in ('c','d','e'))
        h = {r['url']: dict(ok=True, ms=10) for r in rows}
        p = {u: dict(ok=True, height=1080, width=1920) for u in h}
        self.assertEqual([r['url'] for r in build.quality.select(rows, h, p, {}, 3)], ['a','b','c'])
