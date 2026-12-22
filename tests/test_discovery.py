import asyncio
import json
import sys
import unittest
from unittest import mock

import common
from helpers import MockServerTestCase, load_script, quiet, run

discovery = load_script('01_discover_docs.py')

REAL_PAGES = 25   # demo, 4 kinds, 5 members of each
LISTED_PAGES = 26  # The same, plus demo/missing, which the root page links to but Apple doesn't have


class NormalizeIdentifierTests(unittest.TestCase):
    def setUp(self):
        self.crawler = discovery.DocumentationCrawler('/unused')

    def test_the_same_page_in_both_forms_gets_one_path(self):
        """Apple's topic identifiers and reference URLs differ in capitalization.

        The crawler used to lowercase only the first segment, so it listed
        every page twice.
        """
        from_topic = 'doc://com.apple.SwiftData/documentation/SwiftData/ModelContext'
        from_reference_url = '/documentation/swiftdata/modelcontext'
        self.assertEqual(self.crawler.normalize_identifier(from_topic),
                         self.crawler.normalize_identifier(from_reference_url))
        self.assertEqual(self.crawler.normalize_identifier(from_topic), 'swiftdata/modelcontext')

    def test_framework_root(self):
        self.assertEqual(
            self.crawler.normalize_identifier('doc://com.apple.SwiftData/documentation/SwiftData'),
            'swiftdata')

    def test_path_with_dashes_and_symbol_suffixes(self):
        self.assertEqual(
            self.crawler.normalize_identifier(
                'doc://com.apple.SwiftData/documentation/SwiftData/Adopting-inheritance-in-SwiftData'),
            'swiftdata/adopting-inheritance-in-swiftdata')

    def test_already_normalized_path_is_unchanged(self):
        self.assertEqual(self.crawler.normalize_identifier('swift/string'), 'swift/string')


class CrawlTests(MockServerTestCase):
    def setUp(self):
        super().setUp()
        patcher = mock.patch.dict(discovery.FRAMEWORK_ROOTS, {'demo': 'unused'})
        patcher.start()
        self.addCleanup(patcher.stop)

    def crawl(self, rate=1000.0):
        crawler = discovery.DocumentationCrawler(self.dir, ['demo'], rate=rate)
        run(crawler.crawl_all())
        return crawler

    def main(self, *args):
        argv = ['01_discover_docs.py', '--output', str(self.dir), '--rate', '1000', *args]
        with mock.patch.object(sys, 'argv', argv):
            return run(discovery.main())

    def test_each_page_is_listed_once_in_lowercase(self):
        self.crawl()
        pages = json.loads((self.dir / 'index.json').read_text())['frameworks']['demo']
        self.assertEqual(len(pages), LISTED_PAGES)
        self.assertEqual(len(set(pages)), LISTED_PAGES)
        self.assertEqual([p for p in pages if p != p.lower()], [])

    def test_each_page_is_requested_once(self):
        self.crawl()
        paths = [r.path for r in self.server.gets()]
        self.assertEqual(len(paths), LISTED_PAGES)
        self.assertEqual(len({p.lower() for p in paths}), LISTED_PAGES)
        self.assertEqual([p for p in paths if p != p.lower()], [])

    def test_other_frameworks_are_not_crawled(self):
        self.crawl()
        self.assertEqual([r for r in self.server.gets() if r.path.startswith('swift/')], [])

    def test_server_error_is_retried_and_the_page_is_still_discovered(self):
        self.server.queue('demo/widget/m4', 500)
        crawler = self.crawl()
        self.assertEqual(len(self.server.gets('demo/widget/m4')), 2)
        self.assertIn('demo/widget/m4', crawler.url_metadata)
        self.assertEqual(crawler.failed, {})

    def test_a_missing_page_is_not_a_failure(self):
        crawler = self.crawl()
        self.assertEqual(crawler.failed, {})
        self.assertEqual(self.main('--frameworks', 'demo'), 0)

    def test_pages_that_keep_failing_are_reported_and_the_exit_code_is_an_error(self):
        self.server.queue('demo/gadget/m3', 500, times=common.MAX_RETRIES + 1)
        crawler = self.crawl()
        self.assertEqual(list(crawler.failed), [common.page_url('demo/gadget/m3')])
        # The rest of the framework is still discovered
        self.assertIn('demo/widget/m1', crawler.url_metadata)

        self.server.queue('demo/gadget/m3', 500, times=common.MAX_RETRIES + 1)
        with quiet():
            code = self.main('--frameworks', 'demo')
        self.assertEqual(code, 1)

    def test_successful_run_exits_zero_and_writes_the_index(self):
        self.assertEqual(self.main('--frameworks', 'demo'), 0)
        self.assertTrue((self.dir / 'index.json').exists())

    def test_unknown_framework_is_an_error(self):
        self.assertEqual(self.main('--frameworks', 'swiftdta'), 1)

    def test_discovery_stays_within_the_rate_limit(self):
        self.crawl(rate=10.0)  # About 2.6 seconds for 26 pages
        # The old limiter let each batch of 10 through at once
        self.assertLessEqual(self.server.peak_requests_per_second(), 12)


if __name__ == '__main__':
    unittest.main()
