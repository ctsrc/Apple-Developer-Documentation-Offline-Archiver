import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from helpers import SCRIPTS


def paragraph(text):
    return [{'type': 'paragraph', 'inlineContent': [{'type': 'text', 'text': text}]}]


def table_page(header):
    """A page with one table, in the form Apple's JSON uses: 'header' is a
    string, and each row is a list of cells, each a list of blocks"""
    code_cell = [{'type': 'paragraph', 'inlineContent': [{'type': 'codeVoice', 'code': 'nil'}]}]
    rows = [
        [paragraph('Name'), paragraph('Value')],
        [paragraph('a | b'), code_cell],
        [paragraph('empty'), []],
    ]
    return {
        'metadata': {'title': f'Table {header}', 'role': 'article'},
        'primaryContentSections': [
            {'kind': 'content', 'content': [{'type': 'table', 'header': header, 'rows': rows}]}],
    }


class ConverterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls._tmp = tmp
        cls.dir = Path(tmp.name)

        pages = {'demo': {'metadata': {'title': 'Demo landing', 'role': 'collection'}}}
        for header in ('row', 'column', 'both', 'none'):
            pages[f'demo/table-{header}'] = table_page(header)
        pages['other/page'] = {'metadata': {'title': 'Other page', 'role': 'article'}}

        manifest = {}
        for path, data in pages.items():
            file = cls.dir / 'raw-json' / f'{path}.json'
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text(json.dumps(data))
            manifest[path] = {'local_path': f'raw-json/{path}.json'}
        (cls.dir / '.docsync').mkdir()
        (cls.dir / '.docsync' / 'manifest.json').write_text(json.dumps(manifest))

        cls.result = subprocess.run(
            [sys.executable, str(SCRIPTS / '03_json_to_markdown.py'),
             '--base-dir', str(cls.dir), '--frameworks', 'demo'],
            capture_output=True, text=True)

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def markdown(self, path):
        return (self.dir / 'markdown' / path).read_text()

    def test_conversion_succeeds(self):
        self.assertEqual(self.result.returncode, 0, self.result.stderr)
        self.assertIn('Failed: 0', self.result.stdout)

    def test_table_with_a_header_row(self):
        """These pages used to fail with "'str' object has no attribute 'get'" """
        self.assertIn(
            '| Name | Value |\n| --- | --- |\n| a \\| b | `nil` |\n| empty |  |\n',
            self.markdown('demo/table-row.md'))

    def test_table_with_header_row_and_column(self):
        self.assertIn('| Name | Value |\n| --- | --- |\n', self.markdown('demo/table-both.md'))

    def test_tables_without_a_header_row_get_an_empty_one(self):
        for header in ('column', 'none'):
            with self.subTest(header=header):
                self.assertIn(
                    '|  |  |\n| --- | --- |\n| Name | Value |\n| a \\| b | `nil` |\n',
                    self.markdown(f'demo/table-{header}.md'))

    def test_framework_root_page_is_converted(self):
        self.assertIn('# Demo landing', self.markdown('demo.md'))

    def test_other_frameworks_are_left_alone(self):
        self.assertFalse((self.dir / 'markdown' / 'other').exists())


if __name__ == '__main__':
    unittest.main()
