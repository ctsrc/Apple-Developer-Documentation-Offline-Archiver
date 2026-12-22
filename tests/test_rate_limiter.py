import asyncio
import time
import unittest

import helpers  # noqa: F401  (sets up the import path)
from common import RateLimiter


class RateLimiterTests(unittest.TestCase):
    def test_concurrent_waiters_are_spaced_out(self):
        """Tasks that start together must not all fire at once.

        This is the bug the limiter used to have: every task read the clock
        before any task updated it, so a batch of 10 went out together.
        """
        async def run():
            limiter = RateLimiter(20)  # One request every 0.05 seconds
            started = time.monotonic()
            times = []

            async def one():
                await limiter.wait()
                times.append(time.monotonic() - started)

            await asyncio.gather(*[one() for _ in range(10)])
            return max(times)

        # Nine gaps of 0.05 seconds. A limiter that doesn't space them takes about 0.05.
        self.assertGreaterEqual(asyncio.run(run()), 0.40)

    def test_first_request_does_not_wait(self):
        async def run():
            started = time.monotonic()
            await RateLimiter(1).wait()
            return time.monotonic() - started

        self.assertLess(asyncio.run(run()), 0.2)

    def test_idle_time_is_not_saved_up(self):
        """After a quiet period, a burst is still spaced out"""
        async def run():
            limiter = RateLimiter(20)
            await limiter.wait()
            await asyncio.sleep(0.3)  # Long enough for six slots to pass
            started = time.monotonic()
            times = []

            async def one():
                await limiter.wait()
                times.append(time.monotonic() - started)

            await asyncio.gather(*[one() for _ in range(3)])
            return max(times)

        self.assertGreaterEqual(asyncio.run(run()), 0.08)  # Two gaps of 0.05 seconds

    def test_pause_holds_back_the_next_request(self):
        async def run():
            limiter = RateLimiter(1000)
            limiter.pause(0.3)
            started = time.monotonic()
            await limiter.wait()
            return time.monotonic() - started

        self.assertGreaterEqual(asyncio.run(run()), 0.25)

    def test_shorter_pause_does_not_shorten_a_longer_one(self):
        async def run():
            limiter = RateLimiter(1000)
            limiter.pause(0.3)
            limiter.pause(0.01)
            started = time.monotonic()
            await limiter.wait()
            return time.monotonic() - started

        self.assertGreaterEqual(asyncio.run(run()), 0.25)

    def test_rate_must_be_positive(self):
        for rate in (0, -1):
            with self.assertRaises(ValueError):
                RateLimiter(rate)


if __name__ == '__main__':
    unittest.main()
