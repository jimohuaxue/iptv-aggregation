"""Restrict the HTTP(S) media clients, without changing the host's network."""
import os
import shutil
import socket
import subprocess
import sys
import tempfile
from functools import lru_cache
from pathlib import Path


def _check(client, env):
    # Use a local canary and the exact binary. Do not silently run an unguarded
    # static binary, or continue when the loader silently ignores the library.
    with socket.socket() as listener:
        listener.bind(('127.0.0.1', 0))
        listener.listen()
        listener.setblocking(False)
        url = 'http://127.0.0.1:%d/blocked' % listener.getsockname()[1]
        result = subprocess.run([client, '-v', 'error', '-rw_timeout', '250000', '-i', url],
                                env=dict(env, LC_ALL='C'), capture_output=True, timeout=5)
        try:
            connection, _ = listener.accept()
        except BlockingIOError:
            if b'Permission denied' in result.stderr:
                return
        else:
            connection.close()
    raise RuntimeError(f'{Path(client).name}: network guard not active; refusing media checks')


@lru_cache(maxsize=1)
def _guard():
    if not sys.platform.startswith('linux') or not shutil.which('cc'):
        raise RuntimeError('Media checks require Linux, a C compiler and dynamically linked FFmpeg')
    private = tempfile.TemporaryDirectory(prefix='iptv-media-')
    library = Path(private.name) / 'egress.so'
    if any(c in str(library) for c in ' :\t\r\n'):
        raise RuntimeError('Set TMPDIR to a private directory without spaces or colons')
    subprocess.run(['cc', '-O2', '-Wall', '-Werror', '-shared', '-fPIC',
                    str(Path(__file__).with_name('media_egress.c')), '-o', str(library), '-ldl'], check=True)
    env = {'LD_PRELOAD': str(library), 'PATH': os.environ['PATH']}
    for client in ('ffprobe', 'ffmpeg'):
        _check(client, env)
    return private, env


def direct_env():
    # Do not pass CI secrets, credential helpers, proxies or user loader flags.
    return _guard()[1].copy()
