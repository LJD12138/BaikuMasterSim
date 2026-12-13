# -*- coding: utf-8 -*-
"""MPPT V1 载荷长度、静默规则、实装偏差、0xEE 主动绘图推送测试"""

import time
import unittest

from app.protocol.codec import BaikuFrame
from app.simulator.device import VirtualDeviceState
from app.simulator.engine import BaikuSimulatorEngine
from app.simulator.profile import build_profile


def _parse(raw: bytes) -> BaikuFrame:
    from app.protocol.common import calc_checksum
    frame_len = raw[2]
    body = raw[3:3 + frame_len - 1]
    assert raw[-1] == calc_checksum(body)
    return BaikuFrame(raw[1], body[0], body[1], body[2:])


class MpptBase(unittest.TestCase):
    quirks = False

    def setUp(self):
        self.eng = BaikuSimulatorEngine(
            build_profile('mppt', 'v1', emulate_quirks=self.quirks), VirtualDeviceState())
        self.eng.device.auto_tick_enabled = False

    def req(self, cmd, payload=b'\x00', sn=0):
        raw = BaikuFrame(0xEF, cmd, sn, payload).encode()
        return [_parse(b) for b in self.eng.process_incoming_bytes(raw)]

    def poll(self, advance=0.0):
        return [_parse(b) for b in self.eng.poll_async_packets(time.monotonic() + advance)]


class TestLengths(MpptBase):
    def one(self, cmd, payload=b'\x00'):
        frames = self.req(cmd, payload)
        self.assertEqual(len(frames), 1, f'0x{cmd:02X} 应回 1 帧')
        self.assertEqual(frames[0].addr, 0xEF)
        return frames[0]

    def test_overview_20(self):
        p = self.one(0x07).payload
        self.assertEqual(len(p), 20)
        # 06_MPPT分册_V1 §3：0.01W（低功率精确编码，高功率按 int16 钳位）
        self.eng.device.bat_volt = 2500
        self.eng.device.bat_curr = 500
        p_low = self.one(0x07).payload
        self.assertEqual(int.from_bytes(p_low[8:10], 'little', signed=True), 12500)

    def test_battery_64(self):
        self.assertEqual(len(self.one(0x09).payload), 64)

    def test_mppt_io_26(self):
        self.assertEqual(len(self.one(0x0D).payload), 26)

    def test_system_51(self):
        self.assertEqual(len(self.one(0x13).payload), 51)

    def test_chg_pwr_2(self):
        f = self.one(0x40, (800).to_bytes(2, 'little'))
        self.assertEqual((f.cmd, f.payload), (0x41, (800).to_bytes(2, 'little')))
        self.assertEqual(self.eng.device.mppt_chg_pwr_set, 800)

    def test_version_111(self):
        self.assertEqual(len(self.one(0x80).payload), 111)

    def test_version_string_profile_specific(self):
        self.assertEqual(self.eng.device.mppt_sw_ver, 'MPPT_V1_Ver_1')

    def test_system_bus_volt_unit_0v01(self):
        p = self.one(0x13).payload
        self.assertEqual(int.from_bytes(p[10:12], 'little'), 5840)
        self.assertEqual(int.from_bytes(p[12:14], 'little'), 4320)

    def test_print_read_5(self):
        self.assertEqual(len(self.one(0x86).payload), 5)

    def test_protect_param_48(self):
        f = self.one(0x8C)
        self.assertEqual((f.cmd, len(f.payload)), (0x8D, 48))

    def test_test_param_25(self):
        self.assertEqual(len(self.one(0xB0).payload), 25)


class TestSilence(MpptBase):
    def assertSilent(self, cmd, payload=b'\x00'):
        self.assertEqual(self.req(cmd, payload), [], f'0x{cmd:02X} 应静默')

    def test_unimplemented_polls(self):
        self.assertSilent(0x17)
        self.assertSilent(0x1D)

    def test_switch_invalid(self):
        self.assertSilent(0x01, b'\x01')
        self.assertSilent(0x01, bytes([0x03, 0x01]))
        self.assertSilent(0x01, bytes([0x01, 0x02]))

    def test_chg_pwr_bad_len(self):
        self.assertSilent(0x40, b'\x00\x01\x02')
        self.assertSilent(0x40, (801).to_bytes(2, 'little'))

    def test_ota_enter_boot_and_handshake(self):
        ack = self.req(0x88, bytes([0x03]) + (0xAAAAAAAA).to_bytes(4, 'little'))
        self.assertEqual([(f.cmd, f.payload) for f in ack], [(0x89, b'\x00')])
        self.assertEqual(self.eng.device.mppt_state, 7)      # DevState.OTA
        frames = self.req(0xC2, bytes([0x02, 0x0A, 0x00]))
        self.assertEqual([f.cmd for f in frames], [0xC3, 0xC4])
        self.req(0xC8, b'\x00')
        self.assertEqual(self.eng.device.mppt_state, 6)      # DevState.WORK

    def test_unknown_cmd(self):
        self.assertSilent(0x55)


class TestSwitch(MpptBase):
    def test_charge_switch_inout_state(self):
        f = self.req(0x01, bytes([0x01, 0x01]))[0]
        self.assertEqual(f.payload, bytes([0x01, 5]))
        f = self.req(0x01, bytes([0x01, 0x00]))[0]
        self.assertEqual(f.payload, bytes([0x01, 1]))

    def test_discharge_switch(self):
        f = self.req(0x01, bytes([0x02, 0x01]))[0]
        self.assertEqual(f.payload, bytes([0x02, 5]))

    def test_limit_switch_binary(self):
        f = self.req(0x01, bytes([0x08, 0x01]))[0]
        self.assertEqual(f.payload, bytes([0x08, 1]))
        f = self.req(0x01, bytes([0x08, 0x00]))[0]
        self.assertEqual(f.payload, bytes([0x08, 0]))


class TestQuirks(MpptBase):
    quirks = True

    def test_print_4byte_accepted(self):
        f = self.req(0x84, bytes([0x01, 0x00, 0x00, 0x00]))[0]
        self.assertEqual((f.cmd, f.payload), (0x85, b'\x00'))
        self.assertEqual(self.eng.device.print_mask_app, 0x00000001)

    def test_log_unlock_zero_key(self):
        f = self.req(0x8A, b'\x00')[0]
        self.assertEqual((f.cmd, f.payload), (0x8B, b'\x00'))


class TestStrict(MpptBase):
    def test_print_4byte_rejected(self):
        self.assertEqual(self.req(0x84, bytes([0x01, 0x00, 0x00, 0x00])), [])

    def test_log_key_zero_rejected(self):
        f = self.req(0x8A, b'\x00')[0]
        self.assertEqual(f.payload, b'\xFE')

    def test_log_key_ok(self):
        f = self.req(0x8A, b'\x5A')[0]
        self.assertEqual(f.payload, b'\x00')


class TestPlotStream(MpptBase):
    def test_plot_payload_16(self):
        frames = self.poll(advance=1.0)
        self.assertEqual(len(frames), 1)
        self.assertEqual((frames[0].cmd, len(frames[0].payload)), (0xEE, 16))

    def test_plot_disabled(self):
        eng = BaikuSimulatorEngine(build_profile('mppt', 'v1', mppt_plot_enabled=False),
                                   VirtualDeviceState())
        self.assertEqual(eng.poll_async_packets(time.monotonic() + 1.0), [])

    def test_plot_rate_limited(self):
        self.poll(advance=1.0)
        self.assertEqual(self.poll(advance=1.0), [])       # 500ms 内不重复推送
        self.assertEqual(len(self.poll(advance=1.6)), 1)


class TestFieldOffsets(MpptBase):
    def test_overview_fields(self):
        p = self.req(0x07)[0].payload
        self.assertEqual(int.from_bytes(p[2:4], 'little'), self.eng.device.bat_volt)
        self.assertEqual(int.from_bytes(p[4:6], 'little', signed=True),
                         self.eng.device.bat_curr)
        self.assertEqual(p[15], self.eng.device.soc)

    def test_battery_fields(self):
        p = self.req(0x09)[0].payload
        self.assertEqual(int.from_bytes(p[13:15], 'little'), self.eng.device.bat_volt)
        self.assertEqual(int.from_bytes(p[21:23], 'little'), self.eng.device.soc)
        self.assertEqual(int.from_bytes(p[32:34], 'little'), self.eng.device.cycle_cnt)

    def test_mppt_io_fields(self):
        p = self.req(0x0D)[0].payload
        self.assertEqual(int.from_bytes(p[0:2], 'little', signed=True),
                         self.eng.device.pv_volt * 10)
        self.assertEqual(int.from_bytes(p[6:8], 'little', signed=True),
                         self.eng.device.bat_volt)


if __name__ == '__main__':
    unittest.main()
