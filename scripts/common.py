#!/usr/bin/env python3
"""
Shared helpers for the discovery, download, and update scripts
"""

import asyncio
import json
import os
from collections import namedtuple
from pathlib import Path
from typing import Dict, Set

import aiohttp

# Base URL for Apple's documentation JSON. The environment variable lets you
# point the scripts at a mirror or a test server.
DOC_DATA_URL = os.environ.get(
    'APPLE_DOCS_DATA_URL',
    'https://developer.apple.com/tutorials/data/documentation',
).rstrip('/')

# Besides /documentation/, Apple publishes the Human Interface Guidelines under
# /design/ and its tutorials under /tutorials/. Their page paths keep that first
# segment ('design/human-interface-guidelines/color'), which sets them apart
# from documentation pages ('swiftui/view').
SECTIONS = ('design', 'tutorials')

# Reference types in Apple's JSON that point at a documentation page
PAGE_REFERENCE_TYPES = ('topic', 'method', 'property', 'class', 'structure', 'protocol', 'enum')

USER_AGENT = 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36'

MAX_RETRIES = 5
BASE_RETRY_DELAY = 10.0
MAX_RETRY_DELAY = 120.0


def canonical_path(path: str) -> str:
    """Return the one form used for a documentation path.

    Apple's documentation URLs are case-insensitive, and the same page shows
    up with different capitalization in different parts of the JSON. Lowercase
    paths keep each page listed once.
    """
    return path.strip('/').lower()


def data_root() -> str:
    """The folder that holds documentation/, design/, tutorials/ and index/"""
    return DOC_DATA_URL.rsplit('/', 1)[0]


def page_url(doc_path: str) -> str:
    """URL of the JSON for a page path"""
    # A '?' or '#' in a symbol name belongs to the path, not a query or anchor
    doc_path = doc_path.replace('?', '%3F').replace('#', '%23')
    if doc_path.split('/', 1)[0] in SECTIONS:
        return f'{data_root()}/{doc_path}.json'
    return f'{DOC_DATA_URL}/{doc_path}.json'


def doc_path_from_link(link: str) -> str:
    """Turn a link or identifier from Apple's JSON into a page path.

    Understands 'doc://com.apple.x/documentation/Swift/Array', site paths such
    as '/design/human-interface-guidelines', and paths already in page form.
    Returns '' for anything else, such as videos and other web sites.
    """
    link = link.split('#', 1)[0]
    if link.startswith('doc://'):
        bundle, _, rest = link[len('doc://'):].partition('/')
        if not bundle.startswith('com.apple.'):
            return ''
        link = '/' + rest
    if '://' in link:
        return ''
    if link.startswith('/'):
        section, _, rest = link[1:].partition('/')
        section = section.lower()
        if section == 'documentation':
            link = rest
        elif section in SECTIONS and rest:
            link = f'{section}/{rest}'
        else:
            return ''
    path = canonical_path(link)
    # Paths become file names, so refuse anything that could leave the folder
    if '\\' in path or any(part in ('', '.', '..') for part in path.split('/')):
        return ''
    return path


def extract_references(data: dict) -> Set[str]:
    """Page paths of every documentation page that a page's JSON links to"""
    links = []
    for key in ('topicSections', 'relationshipsSections'):
        for section in data.get(key, []):
            links.extend(section.get('identifiers', []))
    for reference in data.get('references', {}).values():
        if isinstance(reference, dict) and reference.get('type') in PAGE_REFERENCE_TYPES:
            links.append(reference.get('url', ''))
    return {path for path in map(doc_path_from_link, links) if path}


def root_of(doc_path: str) -> str:
    """The framework root a page belongs to, such as 'swiftui' or
    'design/human-interface-guidelines'"""
    parts = doc_path.split('/')
    return '/'.join(parts[:2] if parts[0] in SECTIONS else parts[:1])


def matches_frameworks(path: str, frameworks) -> bool:
    """True if a page or root is one of the frameworks, or lies under one"""
    return any(path == fw or path.startswith(f'{fw}/') for fw in frameworks)


def write_json(path: Path, data):
    """Write JSON so that an interrupted run can't leave a half-written file"""
    path = Path(path)
    temp = path.with_name(path.name + '.tmp')
    with open(temp, 'w') as f:
        json.dump(data, f, indent=2)
        f.write('\n')
    os.replace(temp, path)


def merge_case_duplicates(manifest: Dict[str, dict]) -> Dict[str, dict]:
    """Merge manifest entries whose paths differ only in capitalization.

    Files are never deleted: on a case-insensitive file system, the entries
    point to the same file.
    """
    merged: Dict[str, dict] = {}
    for key, value in manifest.items():
        canonical = canonical_path(key)
        if canonical not in merged or key == canonical:
            merged[canonical] = value
    return merged


def load_manifest_file(manifest_file: Path) -> Dict[str, dict]:
    """Read a manifest and merge capitalization duplicates"""
    with open(manifest_file, 'r') as f:
        manifest = json.load(f)
    merged = merge_case_duplicates(manifest)
    if len(merged) != len(manifest):
        print(f"Merged {len(manifest) - len(merged)} manifest entries that differed only by capitalization")
    return merged


class RateLimiter:
    """Limits how often requests start, across all concurrent tasks.

    Each call to wait() reserves the next free time slot before it sleeps, so
    tasks that start together are spaced out instead of firing at once.
    """

    def __init__(self, requests_per_second: float = 5.0):
        if requests_per_second <= 0:
            raise ValueError('requests_per_second must be greater than 0')
        self.delay = 1.0 / requests_per_second
        self._next_slot = 0.0

    async def wait(self):
        loop = asyncio.get_running_loop()
        now = loop.time()
        slot = max(now, self._next_slot)
        self._next_slot = slot + self.delay
        if slot > now:
            await asyncio.sleep(slot - now)

    def pause(self, seconds: float):
        """Hold back every task that has not started its request yet"""
        loop = asyncio.get_running_loop()
        self._next_slot = max(self._next_slot, loop.time() + seconds)


Response = namedtuple('Response', ['status', 'text', 'headers'])


def retry_delay(attempt: int, retry_after=None) -> float:
    """Seconds to wait before a retry: the server's Retry-After value if it
    sent a number, otherwise 10 seconds doubling up to 2 minutes"""
    if retry_after:
        try:
            return min(max(float(retry_after), 1.0), MAX_RETRY_DELAY)
        except ValueError:
            pass
    return min(BASE_RETRY_DELAY * 2 ** attempt, MAX_RETRY_DELAY)


async def fetch(session: aiohttp.ClientSession, url: str, limiter: RateLimiter,
                method: str = 'GET', retries: int = MAX_RETRIES) -> Response:
    """Request a URL under the rate limiter.

    Retries on HTTP 429, HTTP 5xx, and network errors, pausing all requests
    for the retry delay. Returns the final Response. A status of 0 means the
    request never got an answer, and text holds the error message.
    """
    last = Response(0, 'no attempt made', {})
    for attempt in range(retries + 1):
        await limiter.wait()
        retry_after = None
        try:
            async with session.request(method, url, headers={'User-Agent': USER_AGENT}) as resp:
                if resp.status == 429 or resp.status >= 500:
                    last = Response(resp.status, '', resp.headers)
                    retry_after = resp.headers.get('Retry-After')
                else:
                    text = await resp.text() if method == 'GET' else ''
                    return Response(resp.status, text, resp.headers)
        except (aiohttp.ClientError, asyncio.TimeoutError) as e:
            last = Response(0, str(e) or type(e).__name__, {})

        if attempt < retries:
            delay = retry_delay(attempt, retry_after)
            reason = f'HTTP {last.status}' if last.status else last.text
            print(f"\n{reason}: {url}\n  Pausing {delay:.0f}s (retry {attempt + 1} of {retries})")
            limiter.pause(delay)
    return last
