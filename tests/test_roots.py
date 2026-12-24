import json
import sys
import unittest
from unittest import mock

import common
import update_roots
from helpers import SCRIPTS, MockServerTestCase, run
from mock_apple import catalog


class PagePathTests(unittest.TestCase):
    def test_links_to_the_other_sections_keep_the_section_name(self):
        self.assertEqual(
            common.doc_path_from_link('doc://com.apple.HIG/design/Human-Interface-Guidelines/color'),
            'design/human-interface-guidelines/color')
        self.assertEqual(common.doc_path_from_link('/tutorials/swiftui'), 'tutorials/swiftui')

    def test_links_that_are_not_documentation_are_ignored(self):
        for link in ('doc://com.apple.documentation/videos/play/wwdc2025/219',
                     'doc://org.swift.tspl/documentation/the-swift-programming-language',
                     'https://example.com/documentation/x', '/forums/thread/1',
                     '/documentation/a/../../b', ''):
            self.assertEqual(common.doc_path_from_link(link), '', link)

    def test_anchors_are_dropped(self):
        self.assertEqual(common.doc_path_from_link('/documentation/swift/array#Overview'), 'swift/array')

    def test_each_section_has_its_own_url(self):
        base = common.data_root()
        self.assertEqual(common.page_url('swift/array'), f'{base}/documentation/swift/array.json')
        self.assertEqual(common.page_url('tutorials/swiftui'), f'{base}/tutorials/swiftui.json')

    def test_a_question_mark_in_a_symbol_name_stays_in_the_path(self):
        self.assertTrue(common.page_url('swift/??(_:_:)').endswith('swift/%3F%3F(_:_:).json'))

    def test_root_of_a_page(self):
        self.assertEqual(common.root_of('swiftui/view/body'), 'swiftui')
        self.assertEqual(common.root_of('design/human-interface-guidelines/color'),
                         'design/human-interface-guidelines')


class ShippedRootListTests(unittest.TestCase):
    def test_the_list_in_the_repository_is_well_formed(self):
        data = json.loads((SCRIPTS / 'framework_roots.json').read_text(encoding='utf-8'))
        for name in data['roots']:
            self.assertEqual(name, name.lower())
            self.assertEqual(common.root_of(name), name)
        self.assertEqual(set(data['roots']) & set(data['excluded']), set())
        for name in ('swift', 'swiftui', 'uikit', 'foundation', 'design/human-interface-guidelines'):
            self.assertIn(name, data['roots'])


class CatalogTests(MockServerTestCase):
    def update(self):
        argv = ['update_roots.py', '--roots-file', str(self.roots_file)]
        with mock.patch.object(sys, 'argv', argv):
            return run(update_roots.main())

    def test_new_technologies_are_added_once(self):
        self.server.pages['technologies'] = catalog(
            '/documentation/AppKit', '/documentation/demo',
            '/documentation/xcode/build-settings-reference',
            '/design/human-interface-guidelines', '/videos/play/wwdc2025/1')
        self.assertEqual(self.update(), 0)
        expected = ['appkit', 'demo', 'design/human-interface-guidelines', 'xcode']
        self.assertEqual(list(self.read_roots()), expected)

        before = self.roots_file.read_text()
        self.assertEqual(self.update(), 0)
        self.assertEqual(self.roots_file.read_text(), before)

    def test_excluded_roots_stay_out(self):
        self.write_roots('demo', excluded=['dataformats'])
        self.server.pages['technologies'] = catalog('/documentation/dataformats', '/documentation/appkit')
        self.update()
        self.assertEqual(list(self.read_roots()), ['appkit', 'demo'])

    def test_a_catalog_that_cannot_be_read_is_an_error_and_changes_nothing(self):
        before = self.roots_file.read_text()
        self.assertEqual(self.update(), 1)  # The mock has no catalog page: 404
        self.server.pages['technologies'] = {'references': {}}  # Format changed
        self.assertEqual(self.update(), 1)
        self.assertEqual(self.roots_file.read_text(), before)


if __name__ == '__main__':
    unittest.main()
