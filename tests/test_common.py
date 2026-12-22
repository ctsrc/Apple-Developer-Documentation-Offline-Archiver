import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

import helpers  # noqa: F401
import common
from common import canonical_path, merge_case_duplicates, load_manifest_file, page_url, retry_delay


class PathTests(unittest.TestCase):
    def test_canonical_path_lowercases_every_segment(self):
        self.assertEqual(canonical_path('SwiftData/ModelContext'), 'swiftdata/modelcontext')

    def test_canonical_path_strips_slashes(self):
        self.assertEqual(canonical_path('/Swift/Array/'), 'swift/array')

    def test_page_url(self):
        with mock.patch.object(common, 'DOC_DATA_URL', 'http://example.test/docs'):
            self.assertEqual(page_url('swift/array'), 'http://example.test/docs/swift/array.json')


class ManifestMergeTests(unittest.TestCase):
    def test_pair_that_differs_by_case_becomes_one_entry(self):
        merged = merge_case_duplicates({'demo/Widget': {'etag': 'a'}, 'demo/widget': {'etag': 'b'}})
        self.assertEqual(merged, {'demo/widget': {'etag': 'b'}})

    def test_lowercase_entry_wins_whatever_the_order(self):
        merged = merge_case_duplicates({'demo/widget': {'etag': 'b'}, 'demo/Widget': {'etag': 'a'}})
        self.assertEqual(merged, {'demo/widget': {'etag': 'b'}})

    def test_mixed_case_entry_without_a_twin_is_kept_under_its_lowercase_key(self):
        merged = merge_case_duplicates({'demo/Gadget': {'etag': 'c'}})
        self.assertEqual(merged, {'demo/gadget': {'etag': 'c'}})

    def test_load_reports_merges_and_leaves_the_file_alone(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'manifest.json'
            original = json.dumps({'a/B': {}, 'a/b': {}, 'c': {}})
            path.write_text(original)
            out = io.StringIO()
            with redirect_stdout(out):
                manifest = load_manifest_file(path)
            self.assertEqual(sorted(manifest), ['a/b', 'c'])
            self.assertIn('Merged 1 manifest entries', out.getvalue())
            self.assertEqual(path.read_text(), original)


class RetryDelayTests(unittest.TestCase):
    def test_doubles_from_ten_seconds_up_to_two_minutes(self):
        self.assertEqual([retry_delay(n) for n in range(6)], [10, 20, 40, 80, 120, 120])

    def test_uses_retry_after_when_it_is_a_number(self):
        self.assertEqual(retry_delay(0, '30'), 30)

    def test_retry_after_is_limited_to_between_one_second_and_two_minutes(self):
        self.assertEqual(retry_delay(0, '0'), 1)
        self.assertEqual(retry_delay(0, '9999'), 120)

    def test_ignores_retry_after_that_is_not_a_number(self):
        self.assertEqual(retry_delay(1, 'Wed, 21 Oct 2026 07:28:00 GMT'), 20)


if __name__ == '__main__':
    unittest.main()
