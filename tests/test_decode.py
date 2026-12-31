import asyncio
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import probe


class Decode(unittest.TestCase):
    def test_real_decode(self):
        self.assertTrue(hasattr(probe, 'decode_frames'))
        def run(source):
            return asyncio.run(probe.decode_frames(['-f', 'lavfi', '-i', source], 2, 6))
        row = run('testsrc2=size=320x240:rate=12:duration=3')
        self.assertTrue(row['ok'], row)
        self.assertEqual((row['width'], row['height']), (320, 240))
        self.assertGreater(row['first_ms'], 0)
        self.assertGreaterEqual(row['span'], 1.5)
        self.assertFalse(run('testsrc2=rate=10:duration=0.5')['ok'])
        self.assertFalse(run('anullsrc=d=2')['ok'])

    def test_public_inputs(self):
        self.assertTrue(hasattr(probe, 'decode_one'))
        for url in ('file:///dev/null', 'http://127.0.0.1/', 'http://[::1]/', 'http://169.254.1.1/'):
            row = asyncio.run(probe.decode_one({'url': url}, 2, 5))
            self.assertEqual(row.get('err'), 'non_public')
    def test_delayed_first_pts(self):
        # A delayed keyframe must not consume the sample window before decoding.
        args = ['-itsoffset', '8', '-f', 'lavfi', '-i', 'testsrc2=rate=20:duration=3']
        result = asyncio.run(probe.decode_frames(args, 2, 6))
        self.assertTrue(result['ok'], result)
