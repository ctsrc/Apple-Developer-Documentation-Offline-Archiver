"""A small mock of Apple's documentation JSON server, for tests.

It serves a made-up framework called "demo" the way Apple's server does:
URLs are case-insensitive, links between pages use mixed-case identifiers,
and every response has an ETag. Tests can queue failures, change ETags, and
inspect the requests that arrived.

Tests can also add pages under design/ and tutorials/, a technology catalog
(the 'technologies' page), and navigator indexes.
"""

import asyncio
import collections
import threading
import time

from aiohttp import web

Request = collections.namedtuple('Request', ['time', 'method', 'path'])

DEMO_KINDS = ['Widget', 'Gadget', 'Gizmo', 'Guide']
MEMBERS_PER_KIND = 5


def _page(title, topic_ids=(), references=None, sections=None):
    return {
        'metadata': {'title': title, 'role': 'collection'},
        'abstract': [{'type': 'text', 'text': f'{title}.'}],
        'primaryContentSections': sections or [],
        'topicSections': [{'title': 'Topics', 'identifiers': list(topic_ids)}],
        'references': references or {},
    }


def _reference(path, title):
    # Apple's reference URLs are lowercase, but its topic identifiers are not
    return {'type': 'topic', 'url': '/documentation/' + path.lower(), 'title': title}


def navigator(*nodes):
    """A navigator index in the shape Apple serves. Each node is (path, children)."""
    def build(node):
        path, children = node if isinstance(node, tuple) else (node, ())
        return {'path': path, 'title': path.split('/')[-1], 'type': 'article',
                'children': [build(child) for child in children]}
    return {'interfaceLanguages': {'swift': [build(node) for node in nodes]}}


def catalog(*urls):
    """The technology catalog, listing the given site paths"""
    references = {url: {'type': 'topic', 'url': url, 'title': url.split('/')[-1].title()}
                  for url in urls}
    return {'metadata': {'title': 'Technologies'}, 'references': references}


def build_demo_pages():
    """25 pages, keyed by lowercase path: demo, 4 kinds, and 5 members of each.

    The root page also links to a page that doesn't exist (demo/missing) and
    to a page in another framework (swift/array).
    """
    pages = {}
    root_ids = [f'doc://com.apple.Demo/documentation/Demo/{kind}' for kind in DEMO_KINDS]
    root_ids.append('doc://com.apple.Demo/documentation/Demo/Missing')
    root_refs = {f'kind{i}': _reference(f'demo/{kind}', kind) for i, kind in enumerate(DEMO_KINDS)}
    root_refs['other'] = _reference('swift/array', 'Array')
    root_refs['gone'] = _reference('demo/missing', 'Missing')
    pages['demo'] = _page('Demo', root_ids, root_refs)

    for kind in DEMO_KINDS:
        member_ids = [f'doc://com.apple.Demo/documentation/Demo/{kind}/M{i}'
                      for i in range(1, MEMBERS_PER_KIND + 1)]
        member_refs = {f'm{i}': _reference(f'demo/{kind}/m{i}', f'M{i}')
                       for i in range(1, MEMBERS_PER_KIND + 1)}
        pages[f'demo/{kind.lower()}'] = _page(kind, member_ids, member_refs)
        for i in range(1, MEMBERS_PER_KIND + 1):
            pages[f'demo/{kind.lower()}/m{i}'] = _page(f'{kind} M{i}')
    return pages


class MockApple:
    """Runs the mock server on a random local port, in a background thread"""

    def __init__(self, pages=None):
        self.pages = dict(pages if pages is not None else build_demo_pages())
        self.requests = []
        self.indexes = {}  # Navigator indexes by slug; none unless a test adds one
        self.index_requests = []
        self.no_etag = set()
        self.port = None
        self._queued = collections.defaultdict(list)
        self._versions = collections.Counter()
        self._loop = None
        self._thread = None
        self._runner = None

    @property
    def url(self):
        return f'http://127.0.0.1:{self.port}/tutorials/data/documentation'

    # --- Controls for tests

    def queue(self, path, status, times=1, headers=None):
        """Answer the next `times` requests for a page with `status`"""
        self._queued[path.lower()].extend([(status, headers or {})] * times)

    def bump_etag(self, path):
        """Give a page a new ETag, as if Apple had changed it"""
        self._versions[path.lower()] += 1

    # --- What the server saw

    def gets(self, path=None):
        return [r for r in self.requests
                if r.method == 'GET' and (path is None or r.path.lower() == path.lower())]

    def peak_requests_per_second(self, method='GET'):
        """The most requests that started within any one-second window"""
        times = [r.time for r in self.requests if r.method == method]
        return max((sum(1 for u in times if t <= u < t + 1.0) for t in times), default=0)

    # --- Server

    async def _handle_index(self, request):
        slug = request.match_info['slug']
        self.index_requests.append(slug)
        if self._queued[f'index/{slug}']:
            status, headers = self._queued[f'index/{slug}'].pop(0)
            return web.Response(status=status, headers=headers)
        if slug not in self.indexes:
            return web.Response(status=404)
        return web.json_response(self.indexes[slug])

    async def _handle(self, request):
        section = request.match_info['section']
        tail = request.match_info['tail']
        if not tail.endswith('.json'):
            return web.Response(status=404)
        path = tail[:-len('.json')]
        if section != 'documentation':
            path = f'{section}/{path}'
        key = path.lower()
        self.requests.append(Request(time.monotonic(), request.method, path))

        if self._queued[key]:
            status, headers = self._queued[key].pop(0)
            return web.Response(status=status, headers=headers)
        if key not in self.pages:
            return web.Response(status=404)

        headers = {}
        if key not in self.no_etag:
            headers['ETag'] = f'"{key.replace("/", "-")}-v{self._versions[key]}"'
        return web.json_response(self.pages[key], headers=headers)

    def start(self):
        ready = threading.Event()

        def run():
            self._loop = asyncio.new_event_loop()
            asyncio.set_event_loop(self._loop)
            app = web.Application()
            app.router.add_get('/tutorials/data/index/{slug}', self._handle_index)
            app.router.add_get('/tutorials/data/{section:documentation|design|tutorials}/{tail:.*}',
                               self._handle)
            self._runner = web.AppRunner(app, access_log=None)
            self._loop.run_until_complete(self._runner.setup())
            self._loop.run_until_complete(web.TCPSite(self._runner, '127.0.0.1', 0).start())
            self.port = self._runner.addresses[0][1]
            ready.set()
            self._loop.run_forever()
            self._loop.run_until_complete(self._runner.cleanup())
            self._loop.close()

        self._thread = threading.Thread(target=run, daemon=True)
        self._thread.start()
        if not ready.wait(10):
            raise RuntimeError('mock server did not start')

    def stop(self):
        self._loop.call_soon_threadsafe(self._loop.stop)
        self._thread.join(10)
