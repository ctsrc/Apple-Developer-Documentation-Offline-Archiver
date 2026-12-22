import json
import sys
import unittest
from pathlib import Path

import common
from helpers import MockServerTestCase, load_script, quiet, run
from mock_apple import build_demo_pages

update_check = load_script('update_check.py')
update_pull = load_script('update_pull.py')

DEMO_PAGES = sorted(build_demo_pages())  # 25 pages, all lowercase


class UpdateTestCase(MockServerTestCase):
    def setUp(self):
        super().setUp()
        # A second framework, to check that only the changed one is touched
        self.server.pages['other'] = {'metadata': {'title': 'Other', 'role': 'collection'}}
        self.server.pages['other/thing'] = {'metadata': {'title': 'Thing', 'role': 'symbol'}}
        self.all_pages = DEMO_PAGES + ['other', 'other/thing']
        self.download(self.all_pages)
        self.server.requests.clear()

    def check(self, frameworks=None):
        checker = update_check.UpdateChecker(self.dir, rate=1000.0)
        run(checker.check_all_pages(frameworks=frameworks))
        with quiet():
            checker.save_update_cache()
        return checker

    def pull(self, frameworks=None, convert=True):
        puller = update_pull.UpdatePuller(self.dir, rate=1000.0)
        run(puller.pull_updates(frameworks=frameworks))
        if convert and puller.stats['downloaded']:
            with quiet():
                puller.convert_to_markdown()
        return puller

    def modified_paths(self, checker):
        return sorted(p['path'] for p in checker.updates['modified'])


class UpdateCheckTests(UpdateTestCase):
    def test_nothing_changed(self):
        checker = self.check()
        self.assertEqual(checker.updates['modified'], [])
        self.assertEqual(len(checker.updates['unchanged']), len(self.all_pages))
        self.assertEqual(checker.updates['unchecked'], [])

    def test_changed_etag_is_reported(self):
        self.server.bump_etag('demo/widget/m1')
        checker = self.check()
        self.assertEqual(self.modified_paths(checker), ['demo/widget/m1'])
        self.assertEqual(checker.updates['modified'][0]['title'], 'Widget M1')

    def test_only_head_requests_are_made(self):
        self.check()
        self.assertEqual({r.method for r in self.server.requests}, {'HEAD'})
        self.assertEqual(len(self.server.requests), len(self.all_pages))

    def test_page_without_an_etag_is_reported_as_unchecked_not_up_to_date(self):
        self.server.no_etag.add('demo/gizmo/m2')
        checker = self.check()
        self.assertEqual(checker.updates['unchecked'], ['demo/gizmo/m2'])
        self.assertNotIn('demo/gizmo/m2', checker.updates['unchanged'])
        with quiet() as out:
            checker.print_summary()
        self.assertIn('Could not check: 1', out.getvalue())
        self.assertNotIn('up to date', out.getvalue())

    def test_page_removed_from_the_server_is_reported_as_deleted(self):
        del self.server.pages['demo/guide/m5']
        checker = self.check()
        self.assertEqual(checker.updates['deleted'], ['demo/guide/m5'])

    def test_framework_filter_includes_the_framework_root_page(self):
        self.server.bump_etag('demo')
        checker = self.check(frameworks=['demo'])
        self.assertEqual(self.modified_paths(checker), ['demo'])
        self.assertEqual(checker.checked, len(DEMO_PAGES))

    def test_old_manifest_with_duplicate_entries_is_checked_once_per_page(self):
        manifest_file = self.dir / '.docsync' / 'manifest.json'
        manifest = json.loads(manifest_file.read_text())
        manifest['demo/Widget'] = dict(manifest['demo/widget'])
        manifest_file.write_text(json.dumps(manifest))
        self.check()
        paths = [r.path for r in self.server.requests]
        self.assertEqual(len(paths), len(self.all_pages))
        self.assertEqual([p for p in paths if p != p.lower()], [])

    def test_saved_results_include_the_new_counts(self):
        self.server.no_etag.add('demo/gizmo/m2')
        del self.server.pages['demo/guide/m5']
        self.check()
        cache = sorted((self.dir / '.docsync' / 'cache').glob('update_check_*.json'))[-1]
        data = json.loads(cache.read_text())
        self.assertEqual(data['total_checked'], len(self.all_pages))
        self.assertEqual(data['deleted_count'], 1)
        self.assertEqual(data['unchecked_count'], 1)

    def test_check_stays_within_the_rate_limit(self):
        checker = update_check.UpdateChecker(self.dir, rate=10.0)
        run(checker.check_all_pages(frameworks=['demo']))  # 25 pages, about 2.5 seconds
        self.assertLessEqual(self.server.peak_requests_per_second('HEAD'), 12)


class UpdatePullTests(UpdateTestCase):
    def change_page(self, path, title):
        self.server.pages[path] = dict(self.server.pages[path], metadata={'title': title, 'role': 'symbol'})
        self.server.bump_etag(path)

    def test_changed_page_is_downloaded_and_the_manifest_is_updated(self):
        self.change_page('demo/widget/m1', 'Widget M1, revised')
        self.check()
        puller = self.pull(convert=False)

        self.assertEqual(puller.stats['downloaded'], 1)
        saved = json.loads((self.dir / 'raw-json' / 'demo' / 'widget' / 'm1.json').read_text())
        self.assertEqual(saved['metadata']['title'], 'Widget M1, revised')
        self.assertEqual(self.read_manifest()['demo/widget/m1']['etag'], '"demo-widget-m1-v1"')
        # A second check finds nothing new
        self.assertEqual(self.check().updates['modified'], [])

    def test_results_from_an_older_checker_that_list_a_page_twice_download_it_once(self):
        self.change_page('demo/widget/m1', 'Revised')
        self.check()
        cache = sorted((self.dir / '.docsync' / 'cache').glob('update_check_*.json'))[-1]
        data = json.loads(cache.read_text())
        data['updates']['modified'].append({'path': 'demo/Widget/M1', 'title': 'dup', 'url': ''})
        cache.write_text(json.dumps(data))

        self.server.requests.clear()
        self.pull(convert=False)
        self.assertEqual(len(self.server.gets()), 1)

    def test_conversion_covers_only_the_frameworks_that_changed(self):
        self.change_page('demo/widget/m1', 'Revised')
        self.check()
        self.pull()
        markdown = self.dir / 'markdown'
        self.assertTrue((markdown / 'demo' / 'widget' / 'm1.md').exists())
        self.assertTrue((markdown / 'demo.md').exists())  # The framework's own page
        self.assertFalse((markdown / 'other').exists())
        self.assertFalse((markdown / 'other.md').exists())

    def test_framework_filter_includes_the_framework_root_page(self):
        self.change_page('demo', 'Demo, revised')
        self.change_page('other', 'Other, revised')
        self.check()
        puller = self.pull(frameworks=['demo'], convert=False)
        self.assertEqual(puller.stats['downloaded'], 1)
        self.assertEqual([r.path for r in self.server.gets()], ['demo'])

    def test_failed_download_is_counted_and_leaves_the_manifest_entry_alone(self):
        self.change_page('demo/widget/m1', 'Revised')
        self.check()
        self.server.queue('demo/widget/m1', 503, times=common.MAX_RETRIES + 1)
        puller = self.pull(convert=False)
        self.assertEqual(puller.stats['failed'], 1)
        self.assertEqual(self.read_manifest()['demo/widget/m1']['etag'], '"demo-widget-m1-v0"')


if __name__ == '__main__':
    unittest.main()
