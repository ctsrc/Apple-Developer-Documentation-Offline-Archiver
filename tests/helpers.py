"""Shared setup for the tests"""

import asyncio
import contextlib
import importlib.util
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / 'scripts'

# The scripts import `common` as a sibling module
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import common  # noqa: E402
import update_roots  # noqa: E402
from mock_apple import MockApple  # noqa: E402

_loaded = {}


def load_script(filename):
    """Import a script from scripts/. Names that start with a digit can't be
    imported with a normal import statement."""
    if filename not in _loaded:
        spec = importlib.util.spec_from_file_location(
            'script_' + Path(filename).stem.replace('-', '_'), SCRIPTS / filename)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        _loaded[filename] = module
    return _loaded[filename]


@contextlib.contextmanager
def quiet():
    """Hide the scripts' progress bars and messages. Yields the captured stdout."""
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
        yield out


def run(coro):
    with quiet():
        return asyncio.run(coro)


class MockServerTestCase(unittest.TestCase):
    """Starts a mock Apple server and points the scripts at it.

    Retry delays are shortened so failures don't slow the tests down.
    """

    def setUp(self):
        self.server = MockApple()
        self.server.start()
        self.addCleanup(self.server.stop)

        for name, value in (('DOC_DATA_URL', self.server.url), ('BASE_RETRY_DELAY', 0.01)):
            patcher = mock.patch.object(common, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

        # A root list of our own, so tests never write to scripts/framework_roots.json
        self.roots_file = self.dir / 'framework_roots.json'
        self.write_roots('demo')
        patcher = mock.patch.object(update_roots, 'ROOTS_FILE', self.roots_file)
        patcher.start()
        self.addCleanup(patcher.stop)

    def write_roots(self, *names, excluded=()):
        self.roots_file.write_text(json.dumps({
            'roots': {name: {'title': '', 'source': 'seed'} for name in names},
            'excluded': {name: 'excluded by a test' for name in excluded},
        }))

    def read_roots(self):
        return json.loads(self.roots_file.read_text())['roots']

    def download(self, pages, frameworks=None, rate=1000.0):
        """Write an index listing `pages` and run the downloader on it"""
        module = load_script('02_download_json.py')
        index_file = self.dir / 'index.json'
        by_framework = {}
        for page in pages:
            by_framework.setdefault(page.split('/')[0].lower(), []).append(page)
        index_file.write_text(json.dumps({'frameworks': by_framework}))

        downloader = module.DocumentationDownloader(self.dir, index_file, rate=rate)
        run(downloader.download_all(frameworks=frameworks))
        return downloader

    def read_manifest(self):
        return json.loads((self.dir / '.docsync' / 'manifest.json').read_text())
