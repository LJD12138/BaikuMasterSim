# -*- coding: utf-8 -*-
"""com0com 端口对解析、空闲端口选择与配置持久化测试"""

import tempfile
import unittest
from pathlib import Path

from app.virtual_serial import (
    VirtualPair, find_bundled_installer, load_config, parse_pairs, pick_free_pair,
    save_config,
)


class TestVirtualSerial(unittest.TestCase):
    def test_parse_pairs(self):
        text = (
            'CNCA0 PortName=COM20\n'
            'CNCB0 PortName=COM21\n'
            'CNCA1 PortName=COM22\n'
            'CNCB1 PortName=COM23\n'
        )
        self.assertEqual(parse_pairs(text),
                         [('COM20', 'COM21'), ('COM22', 'COM23')])

    def test_parse_pairs_ignores_incomplete(self):
        text = 'CNCA0 PortName=COM20\nCNCA1 PortName=COM22\nCNCB1 PortName=COM23\n'
        self.assertEqual(parse_pairs(text), [('COM22', 'COM23')])

    def test_pick_free_pair(self):
        self.assertEqual(pick_free_pair({20, 21, 22}), (23, 24))
        self.assertEqual(pick_free_pair({20}), (21, 22))
        self.assertEqual(pick_free_pair(set(), start=30), (30, 31))

    def test_config_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'virtual_serial.json'
            save_config(VirtualPair('COM20', 'COM21'), path)
            pair = load_config(path)
            self.assertEqual((pair.sim_port, pair.host_port), ('COM20', 'COM21'))

    def test_load_missing_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIsNone(load_config(Path(tmp) / 'missing.json'))

    def test_bundled_installer_lookup_does_not_crash(self):
        path = find_bundled_installer()
        self.assertTrue(path is None or path.suffix.lower() == '.exe')


if __name__ == '__main__':
    unittest.main()
