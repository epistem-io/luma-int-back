# tests/test_map_rules.py
#
# Run with:  venv/Scripts/python -m unittest tests.test_map_rules
#
# Loaded by file path on purpose: importing the `application` package
# boots Flask + Earth Engine, which unit tests must not do.

import importlib.util
import os
import unittest

_MODULE_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    'application', 'logic', 'luma', 'map_rules.py',
)
_spec = importlib.util.spec_from_file_location('map_rules', _MODULE_PATH)
map_rules = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(map_rules)

parse_map_index = map_rules.parse_map_index
row_map_index = map_rules.row_map_index
save_mode = map_rules.save_mode


class ParseMapIndexTest(unittest.TestCase):
    def test_absent_is_none(self):
        self.assertIsNone(parse_map_index(None))
        self.assertIsNone(parse_map_index(''))

    def test_accepts_one_and_two(self):
        self.assertEqual(parse_map_index('1'), 1)
        self.assertEqual(parse_map_index('2'), 2)
        self.assertEqual(parse_map_index(2), 2)

    def test_rejects_everything_else(self):
        for bad in ('0', '3', '-1', '1.5', 'abc', ' ', 'true'):
            with self.assertRaises(ValueError):
                parse_map_index(bad)


class SaveModeTest(unittest.TestCase):
    def test_missing_row_is_created(self):
        self.assertEqual(save_mode(False, None), 'create')
        self.assertEqual(save_mode(False, 2), 'create')

    def test_generate_map_never_updates(self):
        self.assertEqual(save_mode(True, None), 'keep')

    def test_identify_change_updates(self):
        self.assertEqual(save_mode(True, 1), 'update')
        self.assertEqual(save_mode(True, 2), 'update')


class RowMapIndexTest(unittest.TestCase):
    def test_default_is_map_one(self):
        self.assertEqual(row_map_index(None), 1)
        self.assertEqual(row_map_index(2), 2)


if __name__ == '__main__':
    unittest.main()
