import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))


class Validate(unittest.TestCase):
    def test_guide_regression(self):
        self.assertIsNotNone(importlib.util.find_spec('validate'))
        import validate
        with tempfile.TemporaryDirectory() as t:
            f = Path(t)/'epg.xml'
            f.write_text('<tv><channel id="CCTV5.cn"/><channel id="CCTV5Plus.cn"/>' +
                         ''.join(f'<programme channel="{i}" start="{j}"><title>x</title></programme>'
                                 for i in ('CCTV5.cn','CCTV5Plus.cn') for j in range(5)) + '</tv>')
            with self.assertRaisesRegex(ValueError, 'identical'):
                validate.check_guide(f, {'CCTV5.cn','CCTV5Plus.cn'})
            with self.assertRaisesRegex(ValueError, 'orphan'):
                validate.check_guide(f, {'CCTV5.cn'})

    def test_bad_identity(self):
        self.assertIsNotNone(importlib.util.find_spec('validate'))
        import validate
        for name, cid in [('CCTV-4 中文国际', 'CCTV14.cn'), ('CCTV-5+', 'CCTV5.cn'),
                          ('CCTV-13 新闻', 'CCTV1.cn'), ('江苏卫视','JiangsuBeautyMakeupChannel.cn')]:
            with self.assertRaisesRegex(ValueError, 'identity'):
                validate.check_id(name, cid)
        validate.check_id('CCTV-4K 超高清', 'CCTV4K.cn')
        validate.check_id('CCTV-4（欧）', 'CCTV4Europe.cn')
        validate.check_id('CCTV-5 体育赛事 [1080p]', 'CCTV5Plus.cn')
        validate.check_id('CCTV-5 Plus [720p]', 'CCTV5Plus.cn')
        validate.check_id('CCTV 4 K', 'CCTV4K.cn')
        with self.assertRaisesRegex(ValueError, 'identity'):
            validate.check_id('CCTV 5 体育赛事', 'CCTV5.cn')
    def test_verified_must_decode(self):
        import validate
        self.assertTrue(hasattr(validate, 'check_tier'))
        u = 'https://example.org/b'
        uhd = {u: dict(ok=True, height=2160, width=3840)}
        with self.assertRaisesRegex(ValueError, 'decode'):
            validate.check_tier('iptv_cn_4k_verified', u, uhd, {})
        with self.assertRaisesRegex(ValueError, 'resolution'):
            validate.check_tier('iptv_cn_4k_verified', u, uhd, {u: dict(ok=True, width=1920, height=1080)})
        validate.check_tier('iptv_cn_4k_verified', u, uhd, uhd)
