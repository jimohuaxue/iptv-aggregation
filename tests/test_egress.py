"""Exercise real media clients against a local canary, never a production service."""
import asyncio
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import probe


class Egress(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        probe.direct_env()

    async def test_nested_media_cannot_connect_to_loopback(self):
        hits = []
        def accept(reader, writer):
            hits.append(1)
            writer.close()
        server = await asyncio.start_server(accept, '127.0.0.1', 0)
        port = server.sockets[0].getsockname()[1]
        async with server:
            # Simulate an HLS child URL after the entry-point check.
            body = f'#EXTM3U\n#EXT-X-TARGETDURATION:4\n#EXTINF:4,\nhttp://127.0.0.1:{port}/test.ts\n#EXT-X-ENDLIST\n'.encode()
            for client in ['ffprobe', 'ffmpeg']:
                cmd = [client, '-v', 'error', '-protocol_whitelist', 'pipe,http,tcp,crypto',
                       '-f', 'hls', '-i', 'pipe:0']
                if client == 'ffmpeg':
                    cmd += ['-f', 'null', '-']
                proc = await asyncio.create_subprocess_exec(*cmd, env=probe.direct_env(),
                    stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE)
                _, errors = await asyncio.wait_for(proc.communicate(body), 6)
                self.assertNotEqual(proc.returncode, 0)
                self.assertFalse(hits, client + ': loopback reached')
                self.assertIn(b'127.0.0.1', errors)
