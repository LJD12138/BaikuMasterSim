# -*- coding: utf-8 -*-
"""帧层与公共定义测试：长度边界、半包复位、地址过滤、CRC16、反直觉位图"""

import unittest

from app.protocol.codec import BaikuFrame, BaikuStreamDecoder
from app.protocol.common import (
    calc_checksum, calc_crc16_modbus, errcode_u_from_bms_err, pack_state_t,
)


def frame(addr, cmd, sn=0, payload=b''):
    return BaikuFrame(addr, cmd, sn, payload).encode()


class TestCodec(unittest.TestCase):
    def test_roundtrip_and_checksum(self):
        raw = frame(0x20, 0x07, 0, b'\x00')
        self.assertEqual(raw, bytes.fromhex('AA20040700' + '00' + 'F9'))
        dec = BaikuStreamDecoder({0x20})
        frames = dec.feed(raw)
        self.assertEqual(len(frames), 1)
        self.assertEqual((frames[0].addr, frames[0].cmd, frames[0].payload), (0x20, 0x07, b'\x00'))

    def test_sticky_packets(self):
        data = frame(0x20, 0x07, 0, b'\x00') + frame(0x20, 0x09, 0, b'\x01')
        frames = BaikuStreamDecoder({0x20}).feed(data)
        self.assertEqual([f.cmd for f in frames], [0x07, 0x09])

    def test_half_packet_split(self):
        raw = frame(0x20, 0x0B, 0, b'\x00')
        dec = BaikuStreamDecoder({0x20})
        self.assertEqual(dec.feed(raw[:3], now=0.0), [])
        self.assertEqual(len(dec.feed(raw[3:], now=0.1)), 1)

    def test_len_below_min_rejected(self):
        bad = bytes([0xAA, 0x20, 0x02, 0x07, 0x00, 0x00])
        dec = BaikuStreamDecoder({0x20})
        self.assertEqual(dec.feed(bad), [])
        self.assertEqual(len(dec.feed(frame(0x20, 0x07, 0, b'\x00'), now=0.2)), 1)

    def test_len_above_max_rejected(self):
        bad = bytes([0xAA, 0x20, 0xFD, 0x07, 0x00])
        self.assertEqual(BaikuStreamDecoder({0x20}).feed(bad), [])

    def test_bad_checksum_resync(self):
        raw = bytearray(frame(0x20, 0x07, 0, b'\x00'))
        raw[-1] ^= 0xFF
        dec = BaikuStreamDecoder({0x20})
        self.assertEqual(dec.feed(bytes(raw)), [])
        self.assertEqual(len(dec.feed(frame(0x20, 0x07, 0, b'\x00'), now=0.5)), 1)

    def test_half_packet_timeout_reset(self):
        raw = frame(0x20, 0x09, 0, b'\x00')
        dec = BaikuStreamDecoder({0x20}, half_packet_timeout=0.5)
        dec.feed(raw[:4], now=1.0)
        dec.feed(b'', now=1.6)                     # 超过 500ms，半包复位
        self.assertEqual(dec.resync_count, 1)
        self.assertEqual(len(dec.feed(frame(0x20, 0x07, 0, b'\x00'), now=1.7)), 1)

    def test_half_packet_timeout_preserves_new_frame(self):
        # 旧半包声明长载荷，超时后直接来一帧短新包，不应把新包一并清空
        stale = bytes([0xAA, 0x20, 0x10, 0x07, 0x00])
        dec = BaikuStreamDecoder({0x20}, half_packet_timeout=0.5)
        self.assertEqual(dec.feed(stale, now=0.0), [])
        fresh = frame(0x20, 0x07, 0, b'\x00')
        frames = dec.feed(fresh, now=0.6)
        self.assertEqual(dec.resync_count, 1)
        self.assertEqual(len(frames), 1)
        self.assertEqual(frames[0].cmd, 0x07)

    def test_short_half_packet_and_leading_noise(self):
        good = frame(0x20, 0x07, 0, b'\x00')
        dec = BaikuStreamDecoder({0x20}, half_packet_timeout=0.5)
        # 2 字节中的噪声后紧跟 0xAA 不应被误删
        self.assertEqual(dec.feed(b'\x55' + good[:1], now=1.0), [])
        frames = dec.feed(good[1:], now=1.1)
        self.assertEqual(len(frames), 1)
        # 仅收到 2 字节半包后超时同样复位
        self.assertEqual(dec.feed(good[:2], now=2.0), [])
        frames = dec.feed(good, now=2.6)
        self.assertEqual(dec.resync_count, 1)
        self.assertEqual(len(frames), 1)

    def test_encode_payload_too_long_rejected(self):
        with self.assertRaises(ValueError):
            BaikuFrame(0x20, 0x07, 0, bytes(250)).encode()

    def test_addr_whitelist(self):
        dec = BaikuStreamDecoder({0x20})
        self.assertEqual(dec.feed(frame(0xEF, 0x07, 0, b'\x00')), [])
        self.assertEqual(len(dec.feed(frame(0x20, 0x07, 0, b'\x00'))), 1)

    def test_broadcast_addr_accepted(self):
        dec = BaikuStreamDecoder({0x20})
        self.assertEqual(len(dec.feed(frame(0x00, 0x07, 0, b'\x00'))), 1)


class TestCommon(unittest.TestCase):
    def test_checksum(self):
        self.assertEqual(calc_checksum(b'\x07\x00\x00'), 0xF9)

    def test_crc16_modbus_vector(self):
        self.assertEqual(calc_crc16_modbus(b'123456789'), 0x4B37)

    def test_state_t_discharge_inverted(self):
        # bit1 反逻辑：许可放电 -> bit1=0
        self.assertEqual(pack_state_t(True, True, False, 6) & 0x0003, 0x0001)
        self.assertEqual(pack_state_t(True, False, False, 6) & 0x0003, 0x0003)

    def test_state_t_log_lock_and_sys_state(self):
        v = pack_state_t(True, True, True, 6)
        self.assertEqual(v & 0x0004, 0x0004)
        self.assertEqual(v >> 8, 6)

    def test_bms_err_to_errcode_u_mapping(self):
        # BmsErrCode_N bit17 单体过压 -> ErrCode_U bit0
        self.assertEqual(errcode_u_from_bms_err(1 << 17), 1 << 0)
        # bit12 AFE 丢失 -> bit12
        self.assertEqual(errcode_u_from_bms_err(1 << 12), 1 << 12)


if __name__ == '__main__':
    unittest.main()
