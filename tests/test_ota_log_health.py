# -*- coding: utf-8 -*-
"""OTA V1/V1.1、运行日志流、文本错误日志与健康监控测试"""

import unittest

from app.protocol.codec import BaikuFrame
from app.simulator.device import VirtualDeviceState
from app.simulator.engine import BaikuSimulatorEngine
from app.simulator.profile import build_profile


def _now() -> float:
    import time
    return time.monotonic()


def _parse(raw: bytes) -> BaikuFrame:
    from app.protocol.common import calc_checksum
    frame_len = raw[2]
    body = raw[3:3 + frame_len - 1]
    assert raw[-1] == calc_checksum(body)
    return BaikuFrame(raw[1], body[0], body[1], body[2:])


class Base(unittest.TestCase):
    version = 'v2'
    ota_ver = 'v1.1'

    def setUp(self):
        prof = build_profile('host', self.version, ota_ver=self.ota_ver)
        self.eng = BaikuSimulatorEngine(prof, VirtualDeviceState())
        self.eng.device.auto_tick_enabled = False

    def req(self, cmd, payload=b'', sn=0):
        raw = BaikuFrame(0x20, cmd, sn, payload).encode()
        return [_parse(b) for b in self.eng.process_incoming_bytes(raw)]

    def poll(self, advance: float = 0.0):
        return [_parse(b) for b in self.eng.poll_async_packets(_now() + advance)]

    def start_ota(self, total=12):
        return self.req(0xC2, bytes([0x02]) + total.to_bytes(2, 'little'))


class TestOtaV11(Base):
    def test_handshake_returns_c3_and_c4(self):
        frames = self.start_ota()
        self.assertEqual([f.cmd for f in frames], [0xC3, 0xC4])
        self.assertEqual(frames[0].payload, bytes([0x02, 0x0C, 0x00]))
        self.assertTrue(all(f.addr == 0xEF for f in frames))

    def test_ack_carries_expected_sn(self):
        self.start_ota()
        frames = self.req(0xC5, b'\xAA' * 16, sn=1)
        self.assertEqual(frames[0].cmd, 0xC6)
        self.assertEqual(frames[0].sn, 2)

    def test_sn_wrap_after_255(self):
        self.start_ota()
        for sn in range(1, 256):
            frames = self.req(0xC5, b'\x01', sn=sn)
        self.assertEqual(frames[0].sn, 0)          # 第 255 包后期望 0
        frames = self.req(0xC5, b'\x01', sn=0)
        self.assertEqual(frames[0].sn, 1)

    def test_duplicate_frame_skips_write(self):
        self.start_ota()
        self.req(0xC5, b'\x01' * 10, sn=1)
        frames = self.req(0xC5, b'\x01' * 10, sn=1)     # 重复帧
        self.assertEqual(frames[0].cmd, 0xC6)
        self.assertEqual(frames[0].sn, 2)
        self.assertEqual(self.eng.ota.received_packs, 1)

    def test_out_of_order_cancels(self):
        self.start_ota()
        self.req(0xC5, b'\x01', sn=1)
        frames = self.req(0xC5, b'\x01', sn=5)
        self.assertEqual(frames[0].cmd, 0xC8)

    def test_nak_injection(self):
        self.start_ota()
        self.eng.ota.inject_nak_at_packet = 2
        self.req(0xC5, b'\x01', sn=1)
        frames = self.req(0xC5, b'\x01', sn=2)
        self.assertEqual(frames[0].cmd, 0xC4)

    def test_resend_on_timeout(self):
        self.start_ota()
        self.req(0xC5, b'\x01', sn=1)
        self.eng.ota.last_packet_ts -= 2.1
        frames = self.poll()
        self.assertEqual((frames[0].cmd, frames[0].sn), (0xC6, 2))

    def test_c7_silent_and_back_to_work(self):
        self.start_ota()
        for sn in range(1, 11):
            self.req(0xC5, b'\x01', sn=sn)
        self.assertEqual(self.req(0xC7, b'\x00'), [])
        self.assertEqual(self.eng.ota.state, 0)
        self.assertEqual(self.eng.device.sys_state, 6)

    def test_c8_accepts_one_byte(self):
        self.start_ota()
        self.assertEqual(self.req(0xC8, b'\x00'), [])
        self.assertEqual(self.eng.ota.state, 0)


class TestOtaV1(Base):
    ota_ver = 'v1'

    def test_ack_sn_fixed_zero(self):
        self.start_ota()
        frames = self.req(0xC5, b'\x01', sn=1)
        self.assertEqual((frames[0].cmd, frames[0].sn), (0xC6, 0))

    def test_no_resend(self):
        self.start_ota()
        self.req(0xC5, b'\x01', sn=1)
        self.eng.ota.last_packet_ts -= 5
        self.assertEqual(self.poll(), [])


class TestLogs(Base):
    def test_unlock_ok_and_bad_key(self):
        self.assertTrue(self.eng.device.log_lock)
        self.assertEqual(self.req(0x8A, b'\x5A')[0].payload, b'\x00')
        self.assertFalse(self.eng.device.log_lock)
        self.assertEqual(self.req(0x8A, b'\x00')[0].payload, b'\xFE')

    def test_latest_slot_after_ring_wrap(self):
        lm = self.eng.log
        for _ in range(lm.slot_count + 5):
            lm.append_record()
        self.assertEqual(lm.latest_slot(), (lm.seq - 1) % lm.slot_count)
        self.assertNotEqual(lm.latest_slot(), lm.used_slots() - 1)

    def test_batch_stream_ends_with_empty(self):
        self.req(0x8A, b'\x5A')
        self.assertEqual(self.req(0xB4, b'\xFF\xFF'), [])
        frames = self.poll(advance=1.0)
        self.assertGreater(len(frames), 1)
        self.assertTrue(all(f.cmd == 0xB5 for f in frames))
        self.assertTrue(all(len(f.payload) == 46 for f in frames[:-1]))
        self.assertEqual(frames[-1].payload, b'')

    def test_batch_stream_count_zero_only_end_frame(self):
        self.req(0x8A, b'\x5A')
        self.assertEqual(self.req(0xB4, b'\x00\x00'), [])
        frames = self.poll(advance=0.1)
        self.assertEqual(len(frames), 1)
        self.assertEqual((frames[0].cmd, frames[0].payload), (0xB5, b''))

    def test_read_slot_49(self):
        frames = self.req(0xB6, b'\x00\x00')
        self.assertEqual(frames[0].cmd, 0xB7)
        self.assertEqual(len(frames[0].payload), 49)
        self.assertEqual(frames[0].payload[0], 0x01)

    def test_bad_crc_slot(self):
        self.eng.log.inject_bad_crc(0)
        frames = self.req(0xB6, b'\x00\x00')
        self.assertEqual(frames[0].payload[0], 0x02)

    def test_reset_returns_b9(self):
        self.assertEqual(self.req(0xB8, b'\x5A', sn=5), [])
        frames = self.poll()
        self.assertEqual((frames[0].cmd, frames[0].payload, frames[0].sn), (0xB9, b'\x00', 5))

    def test_reset_bad_key_silent(self):
        self.assertEqual(self.req(0xB8, b'\x00'), [])

    def test_log_auto_append_1hz(self):
        before = self.eng.log.used_slots()
        self.poll(advance=0.0)
        self.assertEqual(self.eng.log.used_slots(), before + 1)
        self.poll(advance=0.5)
        self.assertEqual(self.eng.log.used_slots(), before + 1)
        self.poll(advance=1.0)
        self.assertEqual(self.eng.log.used_slots(), before + 2)


class TestHealth(Base):
    def test_cap_26(self):
        frames = self.req(0xD4, b'\x00')
        self.assertEqual(len(frames[0].payload), 26)

    def test_summary_56(self):
        frames = self.req(0xD4, b'\x01')
        self.assertEqual(len(frames[0].payload), 56)

    def test_tasks_paged(self):
        frames = self.req(0xD4, b'\x02\x00')
        self.assertEqual(len(frames[0].payload), 10 + 26 * 8)
        frames = self.req(0xD4, b'\x02\x08')
        self.assertEqual(len(frames[0].payload), 10)

    def test_queues_4_plus_18m(self):
        frames = self.req(0xD4, b'\x03')
        self.assertEqual(len(frames[0].payload), 4 + 18 * 4)

    def test_reset_latch(self):
        self.eng.set_health_alarm(0x02)
        frames = self.req(0xD4, b'\x01')
        self.assertTrue(int.from_bytes(frames[0].payload[30:32], 'little') & 0x02)
        frames = self.req(0xD4, b'\x04\x03')
        self.assertEqual(frames[0].payload[:3], bytes([0x04, 0x00, 0x03]))
        frames = self.req(0xD4, b'\x01')
        self.assertEqual(int.from_bytes(frames[0].payload[32:34], 'little'), 0)

    def test_bad_subcmd_returns_error(self):
        frames = self.req(0xD4, b'\x09')
        self.assertEqual(len(frames[0].payload), 2)
        self.assertEqual(frames[0].payload[1], 0xFE)      # -2 子命令不支持

    def test_disabled_silent(self):
        prof = build_profile('host', 'v2', health_monitor_enabled=False)
        eng = BaikuSimulatorEngine(prof, VirtualDeviceState())
        raw = BaikuFrame(0x20, 0xD4, 0, b'\x01').encode()
        self.assertEqual(eng.process_incoming_bytes(raw), [])


if __name__ == '__main__':
    unittest.main()
