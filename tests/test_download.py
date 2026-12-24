import json
import unittest

from helpers import MockServerTestCase, load_script, run

ALL_PAGES = ['demo'] + [f'demo/{k}' for k in ('widget', 'gadget', 'gizmo', 'guide')] + [
    f'demo/{k}/m{i}' for k in ('widget', 'gadget', 'gizmo', 'guide') for i in range(1, 6)]


def mixed_case(path):
    return '/'.join(part[:1].upper() + part[1:] for part in path.split('/'))


class DownloadTests(MockServerTestCase):
    def test_pages_listed_twice_are_downloaded_once(self):
        """An index from the older crawler lists most pages under two capitalizations"""
        legacy_index = ALL_PAGES + [mixed_case(p) for p in ALL_PAGES if p != 'demo']
        downloader = self.download(legacy_index)

        self.assertEqual(downloader.stats['downloaded'], len(ALL_PAGES))
        self.assertEqual(downloader.stats['failed'], 0)
        paths = [r.path for r in self.server.gets()]
        self.assertEqual(len(paths), len(ALL_PAGES))
        self.assertEqual([p for p in paths if p != p.lower()], [])

    def test_manifest_has_lowercase_keys_and_the_servers_etag(self):
        self.download(ALL_PAGES)
        manifest = self.read_manifest()
        self.assertEqual(sorted(manifest), sorted(ALL_PAGES))
        self.assertEqual(manifest['demo/widget']['etag'], '"demo-widget-v0"')
        self.assertEqual(manifest['demo/widget']['title'], 'Widget')
        self.assertEqual(manifest['demo/widget']['local_path'], 'raw-json/demo/widget.json')

    def test_json_files_are_saved(self):
        self.download(ALL_PAGES)
        data = json.loads((self.dir / 'raw-json' / 'demo' / 'widget' / 'm1.json').read_text())
        self.assertEqual(data['metadata']['title'], 'Widget M1')

    def test_old_manifest_with_duplicate_entries_is_merged_and_not_downloaded_again(self):
        manifest_file = self.dir / '.docsync' / 'manifest.json'
        manifest_file.parent.mkdir()
        manifest_file.write_text(json.dumps({
            'demo/Widget': {'etag': 'old-duplicate'},
            'demo/widget': {'etag': 'kept'},
            'demo/Gadget': {'etag': 'mixed-case-only'},
        }))
        downloader = self.download(ALL_PAGES)

        self.assertEqual(downloader.stats['skipped'], 2)
        self.assertEqual(self.server.gets('demo/widget'), [])
        self.assertEqual(self.server.gets('demo/gadget'), [])
        manifest = self.read_manifest()
        self.assertEqual(manifest['demo/widget']['etag'], 'kept')
        self.assertEqual(manifest['demo/gadget']['etag'], 'mixed-case-only')
        self.assertEqual(len(manifest), len(ALL_PAGES))
        self.assertEqual([k for k in manifest if k != k.lower()], [])

    def test_skipped_count_only_includes_the_selected_frameworks(self):
        manifest_file = self.dir / '.docsync' / 'manifest.json'
        manifest_file.parent.mkdir()
        manifest_file.write_text(json.dumps({'other/page': {'etag': 'x'}}))
        downloader = self.download(ALL_PAGES, frameworks=['demo'])
        self.assertEqual(downloader.stats['skipped'], 0)

    def test_a_missing_page_counts_as_failed(self):
        downloader = self.download(['demo/widget', 'demo/missing'])
        self.assertEqual(downloader.stats['downloaded'], 1)
        self.assertEqual(downloader.stats['failed'], 1)
        self.assertNotIn('demo/missing', self.read_manifest())

    def test_a_page_that_keeps_failing_counts_as_failed(self):
        self.server.queue('demo/widget', 503, times=100)
        downloader = self.download(['demo/widget', 'demo/gadget'])
        self.assertEqual(downloader.stats['downloaded'], 1)
        self.assertEqual(downloader.stats['failed'], 1)

    def test_download_stays_within_the_rate_limit(self):
        self.download(ALL_PAGES, rate=10.0)  # About 2.5 seconds for 25 pages
        self.assertLessEqual(self.server.peak_requests_per_second(), 12)


class LinkFollowingTests(MockServerTestCase):
    def download_indexed(self, frameworks, indexed, pages=None):
        index_file = self.dir / 'index.json'
        index_file.write_text(json.dumps({'frameworks': frameworks, 'indexed_roots': indexed}))
        downloader = load_script('02_download_json.py').DocumentationDownloader(
            self.dir, index_file, rate=1000.0)
        run(downloader.download_all(frameworks=pages))
        return downloader

    def test_pages_the_index_left_out_are_downloaded(self):
        downloader = self.download_indexed({'demo': ['demo']}, indexed=['demo'])

        self.assertEqual(downloader.stats['downloaded'], len(ALL_PAGES))
        self.assertEqual(downloader.stats['failed'], 1)  # demo/missing is linked but absent
        self.assertEqual(sorted(self.read_manifest()), sorted(ALL_PAGES))
        linked = json.loads((self.dir / '.docsync' / 'linked.json').read_text())
        self.assertEqual(sorted(linked), sorted(ALL_PAGES[1:] + ['demo/missing']))

    def test_a_later_run_retries_linked_pages_even_after_rediscovery(self):
        self.server.queue('demo/widget', 503, times=100)
        self.download_indexed({'demo': ['demo']}, indexed=['demo'])
        self.assertNotIn('demo/widget', self.read_manifest())

        # Rediscovery rewrites index.json without the linked pages
        self.server._queued.clear()
        self.download_indexed({'demo': ['demo']}, indexed=['demo'])
        self.assertEqual(sorted(self.read_manifest()), sorted(ALL_PAGES))

    def test_other_frameworks_are_recorded_but_not_downloaded(self):
        downloader = self.download_indexed({'demo': ['demo']}, indexed=['demo'])
        self.assertEqual(downloader.new_roots, ['swift'])
        self.assertIn('swift', self.read_roots())
        self.assertEqual(self.server.gets('swift/array'), [])

    def test_crawled_frameworks_download_only_what_is_listed(self):
        downloader = self.download_indexed({'demo': ['demo']}, indexed=[])
        self.assertEqual(downloader.stats['downloaded'], 1)

    def test_design_pages_are_fetched_from_the_design_section(self):
        self.server.pages['design/guide/color'] = {'metadata': {'title': 'Color'}}
        downloader = self.download_indexed(
            {'design/guide': ['design/guide/color'], 'demo': ['demo']}, indexed=[], pages=['design'])
        self.assertEqual(downloader.stats['downloaded'], 1)
        self.assertEqual(self.server.gets('demo'), [])
        self.assertTrue((self.dir / 'raw-json' / 'design' / 'guide' / 'color.json').exists())


if __name__ == '__main__':
    unittest.main()
