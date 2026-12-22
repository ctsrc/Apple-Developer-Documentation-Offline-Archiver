#!/usr/bin/env python3
"""
Shared helpers for the discovery, download, and update scripts
"""

import asyncio
import json
import os
from collections import namedtuple
from pathlib import Path
from typing import Dict

import aiohttp

# Base URL for Apple's documentation JSON. The environment variable lets you
# point the scripts at a mirror or a test server.
DOC_DATA_URL = os.environ.get(
    'APPLE_DOCS_DATA_URL',
    'https://developer.apple.com/tutorials/data/documentation',
).rstrip('/')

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


def page_url(doc_path: str) -> str:
    """URL of the JSON for a documentation path"""
    return f'{DOC_DATA_URL}/{doc_path}.json'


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
