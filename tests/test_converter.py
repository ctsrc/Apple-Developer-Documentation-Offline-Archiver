import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from helpers import SCRIPTS, load_script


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


class PageShapeTests(unittest.TestCase):
    """The shapes used by the HIG, tutorial and REST API pages"""

    def convert(self, data, path='design/guide/color'):
        with tempfile.TemporaryDirectory() as tmp:
            converter = load_script('03_json_to_markdown.py').AppleDocConverter(Path(tmp))
            source = Path(tmp) / 'page.json'
            source.write_text(json.dumps(data))
            converter.current_path = path
            return converter.convert_json_to_markdown(source)

    def content(self, *blocks, references=None):
        return self.convert({'references': references or {},
                             'primaryContentSections': [{'kind': 'content', 'content': list(blocks)}]})

    def test_headings_keep_their_words(self):
        self.assertIn('## Best practices\n', self.content(
            {'type': 'heading', 'level': 2, 'text': 'Best practices'}))

    def test_text_inside_columns_and_tabs_is_kept(self):
        markdown = self.content(
            {'type': 'row', 'columns': [{'content': paragraph('left')}, {'content': paragraph('right')}]},
            {'type': 'tabNavigator', 'tabs': [{'title': 'Swift', 'content': paragraph('in a tab')}]})
        for text in ('left', 'right', '**Swift**', 'in a tab'):
            self.assertIn(text, markdown)

    def test_link_lists_point_at_the_local_files(self):
        identifier = 'doc://com.apple.HIG/design/Guide/layout'
        markdown = self.content(
            {'type': 'links', 'items': [identifier]},
            references={identifier: {'title': 'Layout', 'url': '/design/guide/layout'}})
        self.assertIn('- [Layout](<layout.md>)', markdown)

    def test_tutorial_steps_and_their_code_are_kept(self):
        markdown = self.convert({
            'metadata': {'title': 'Tutorial'},
            'references': {'App.swift': {'type': 'file', 'fileName': 'App.swift', 'syntax': 'swift',
                                         'content': ['import SwiftUI', '']}},
            'sections': [
                {'kind': 'tasks', 'tasks': [{'title': 'Make a view', 'stepsSection': [
                    paragraph('before the steps')[0],
                    {'type': 'step', 'content': paragraph('Open Xcode'), 'code': 'App.swift'}]}]},
                {'kind': 'assessments', 'assessments': [{'title': paragraph('Which one?'), 'choices': [
                    {'content': paragraph('this one'), 'isCorrect': True}]}]},
            ]}, path='tutorials/swiftui/views')
        for text in ('## Make a view', 'before the steps', '### Step 1\n\nOpen Xcode',
                     '```swift\nimport SwiftUI', 'Which one?', '**Correct choice:**'):
            self.assertIn(text, markdown)
        self.assertNotIn('### Step 2', markdown)

    def test_rest_api_sections_are_kept(self):
        markdown = self.convert({'primaryContentSections': [
            {'kind': 'restEndpoint', 'title': 'URL',
             'tokens': [{'text': 'GET '}, {'text': 'https://api.example.com/v1/items'}]},
            {'kind': 'restParameters', 'title': 'Path Parameters', 'items': [
                {'name': 'id', 'required': True, 'type': [{'text': 'string'}], 'content': paragraph('Item')}]},
            {'kind': 'restResponses', 'title': 'Response Codes', 'items': [
                {'status': 404, 'reason': 'Not Found', 'content': paragraph('No such item')}]},
        ]})
        for text in ('GET https://api.example.com/v1/items', '- **id** (`string`, required): Item',
                     '- **404 Not Found**: No such item'):
            self.assertIn(text, markdown)


if __name__ == '__main__':
    unittest.main()
