import asyncio
import socket
import time
import unittest

import aiohttp

import common
from common import RateLimiter, fetch
from helpers import MockServerTestCase, quiet


def get(url, limiter=None, **kwargs):
    async def run():
        async with aiohttp.ClientSession() as session:
            return await fetch(session, url, limiter or RateLimiter(1000), **kwargs)
    with quiet():
        return asyncio.run(run())


class FetchTests(MockServerTestCase):
    def url(self, path):
        return common.page_url(path)

    def test_returns_status_body_and_headers(self):
        response = get(self.url('demo/widget'))
        self.assertEqual(response.status, 200)
        self.assertIn('"title": "Widget"', response.text)
        self.assertEqual(response.headers['ETag'], '"demo-widget-v0"')

    def test_page_paths_are_case_insensitive(self):
        self.assertEqual(get(self.url('Demo/Widget')).status, 200)

    def test_not_found_is_returned_without_retrying(self):
        response = get(self.url('demo/nope'))
        self.assertEqual(response.status, 404)
        self.assertEqual(len(self.server.gets('demo/nope')), 1)

    def test_server_error_is_retried(self):
        self.server.queue('demo/widget', 500)
        response = get(self.url('demo/widget'))
        self.assertEqual(response.status, 200)
        self.assertEqual(len(self.server.gets('demo/widget')), 2)

    def test_retry_after_is_honored(self):
        self.server.queue('demo/widget', 429, headers={'Retry-After': '1'})
        started = time.monotonic()
        response = get(self.url('demo/widget'))
        self.assertEqual(response.status, 200)
        self.assertGreaterEqual(time.monotonic() - started, 0.9)

    def test_gives_up_after_the_retries_and_returns_the_last_response(self):
        self.server.queue('demo/widget', 429, times=10)
        response = get(self.url('demo/widget'), retries=2)
        self.assertEqual(response.status, 429)
        self.assertEqual(len(self.server.gets('demo/widget')), 3)

    def test_network_error_has_status_zero_and_a_message(self):
        with socket.socket() as s:  # Find a port nothing is listening on
            s.bind(('127.0.0.1', 0))
            port = s.getsockname()[1]
        response = get(f'http://127.0.0.1:{port}/x.json', retries=1)
        self.assertEqual(response.status, 0)
        self.assertTrue(response.text)

    def test_head_request_has_headers_and_no_body(self):
        response = get(self.url('demo/widget'), method='HEAD')
        self.assertEqual(response.status, 200)
        self.assertEqual(response.text, '')
        self.assertEqual(response.headers['ETag'], '"demo-widget-v0"')
        self.assertEqual(self.server.requests[-1].method, 'HEAD')

    def test_concurrent_requests_stay_within_the_rate_limit(self):
        """25 requests started together at 10 requests per second"""
        async def run():
            limiter = RateLimiter(10)
            async with aiohttp.ClientSession() as session:
                await asyncio.gather(*[
                    fetch(session, self.url('demo/widget'), limiter) for _ in range(25)])

        started = time.monotonic()
        with quiet():
            asyncio.run(run())
        self.assertGreaterEqual(time.monotonic() - started, 2.2)  # 24 gaps of 0.1 seconds
        # The most the server saw in any second. The old limiter let all 25 through at once.
        self.assertLessEqual(self.server.peak_requests_per_second(), 12)


if __name__ == '__main__':
    unittest.main()
