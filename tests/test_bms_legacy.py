# -*- coding: utf-8 -*-
"""BMS V1 / V2 载荷长度、链路差异与静默规则测试"""

import struct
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


class BmsLegacyBase(unittest.TestCase):
    version = 'v2'
    link = 'external'
    role = 'master'

    def setUp(self):
        self.eng = BaikuSimulatorEngine(
            build_profile('bms', self.version, role=self.role, link=self.link),
            VirtualDeviceState())
        self.eng.device.auto_tick_enabled = False

    def req(self, cmd, payload=b'\x00', sn=0, addr=None):
        if addr is None:
            if self.version == 'v1':
                addr = 0xEE if self.role == 'slave' else (0xEF if self.link == 'external' else 0x01)
            else:
                addr = 0x11 if self.role == 'slave' else 0x10
        raw = BaikuFrame(addr, cmd, sn, payload).encode()
        return [_parse(b) for b in self.eng.process_incoming_bytes(raw)]

    def one(self, cmd, payload=b'\x00'):
        frames = self.req(cmd, payload)
        self.assertEqual(len(frames), 1, f'0x{cmd:02X} 应回 1 帧')
        return frames[0]

    def poll(self, now):
        return [_parse(b) for b in self.eng.poll_async_packets(now)]


class TestBmsV2(BmsLegacyBase):
    version = 'v2'

    def test_lengths(self):
        expect = {0x07: 21, 0x09: 65, 0x0D: 29, 0x13: 52,
                  0x17: 19 + 7, 0x19: 37, 0x1B: 57, 0x1D: 78, 0xB0: 27}
        for cmd, length in expect.items():
            self.assertEqual(len(self.one(cmd).payload), length, f'0x{cmd:02X}')

    def test_overview_power_unit(self):
        p = self.one(0x07).payload
        expect = int(self.eng.device.bat_volt * self.eng.device.bat_curr / 1000)
        self.assertEqual(int.from_bytes(p[8:10], 'little', signed=True), expect)

    def test_chg_pwr_ext_2byte(self):
        f = self.one(0x40, (800).to_bytes(2, 'little'))
        self.assertEqual((f.cmd, f.payload), (0x41, (800).to_bytes(2, 'little')))
        self.assertEqual(self.req(0x40, (1601).to_bytes(2, 'little')), [])
        self.assertEqual(self.req(0x40, b'\x00' + (800).to_bytes(2, 'little')), [])

    def test_0x8a_log_unlock(self):
        f = self.one(0x8A, b'\x5A')
        self.assertEqual((f.cmd, f.payload), (0x8B, b'\x00'))

    def test_cali_2byte(self):
        f = self.one(0x44, b'\x00')
        self.assertEqual((f.cmd, len(f.payload)), (0x45, 2))

    def test_mem_three_items(self):
        for obj, item, length in ((0x05, 0x01, 60), (0x07, 0x01, 89)):
            f = self.one(0x80, bytes([0x02, obj, item]))
            self.assertEqual(len(f.payload), 3 + length)
        self.assertEqual(self.req(0x80, bytes([0x02, 0x00, 0x00]))[0].payload, b'\xFD')

    def test_mem_write_checks_110(self):
        self.assertEqual(self.req(0x82, bytes(110))[0].payload, b'\x00')
        self.assertEqual(self.req(0x82, bytes(109))[0].payload, b'\xFF')

    def test_no_sox_stream(self):
        self.assertEqual(self.req(0xD0, bytes([0x00, 0xFA, 0x00, 0x04])), [])
        self.assertEqual(self.req(0xD6, b'\x00'), [])

    def test_para_task_limit(self):
        self.eng.device.set_para_online(12)
        self.assertEqual(self.req(0x17), [])

    def test_0xb1_v2_curr_order_dsg_then_chg(self):
        self.eng.device.bat_curr = -500
        p = self.one(0xB0).payload
        dsg = int.from_bytes(p[23:25], 'little', signed=True)
        chg = int.from_bytes(p[25:27], 'little', signed=True)
        self.assertEqual((dsg, chg), (500, 0))

    def test_switch_objects(self):
        self.assertEqual(len(self.req(0x01, bytes([0x09, 0x01]))), 1)
        self.assertEqual(self.req(0x01, bytes([0x0A, 0x01])), [])
        # 0x01/0x02 应控制充/放 MOS，而非 Host USB/LED
        f_chg = self.one(0x01, bytes([0x01, 0x00]))
        self.assertEqual(f_chg.payload, bytes([0x01, 0x00]))
        self.assertEqual(self.eng.device.chg_mos_state, 1)
        self.assertEqual(self.eng.device.usb_state, 6)
        f_dsg = self.one(0x01, bytes([0x02, 0x00]))
        self.assertEqual(f_dsg.payload, bytes([0x02, 0x00]))
        self.assertEqual(self.eng.device.dsg_mos_state, 1)
        self.assertEqual(self.eng.device.led_state, 6)


class TestBmsV2Internal(BmsLegacyBase):
    version = 'v2'
    link = 'internal'

    def test_overview_37_137(self):
        self.assertEqual(len(self.one(0x07, b'\x10').payload), 37)
        self.assertEqual(len(self.one(0x07, b'\x11').payload), 137)

    def test_overview_legacy_00_01_02(self):
        self.assertEqual(len(self.one(0x07, b'\x00').payload), 33)
        self.assertEqual(len(self.one(0x07, b'\x01').payload), 123)
        self.assertEqual(len(self.one(0x07, b'\x02').payload), 20)

    def test_chg_pwr_int_3byte(self):
        f = self.one(0x40, b'\x00' + (5000).to_bytes(2, 'little'))
        self.assertEqual((f.cmd, len(f.payload)), (0x41, 3))

    def test_external_only_silent(self):
        for cmd in (0x09, 0x0D, 0x13, 0xB0, 0xB2):
            self.assertEqual(self.req(cmd), [], f'0x{cmd:02X}')


class TestBmsV1(BmsLegacyBase):
    version = 'v1'

    def test_lengths(self):
        expect = {0x07: 20, 0x09: 66, 0x0D: 26, 0x13: 47,
                  0x17: 24 + 7, 0x19: 37, 0x1B: 52, 0x1D: 78, 0xB0: 25}
        for cmd, length in expect.items():
            self.assertEqual(len(self.one(cmd).payload), length, f'0x{cmd:02X}')

    def test_memory_trio(self):
        self.assertEqual(len(self.one(0x80, b'').payload), 110)
        self.assertEqual(len(self.one(0x8A, b'\x00').payload), 87)
        self.assertEqual(len(self.one(0x8C, b'\x00').payload), 48)

    def test_0x8a_is_memory_not_log_unlock(self):
        f = self.one(0x8A, b'\x5A')
        self.assertEqual((f.cmd, len(f.payload)), (0x8B, 87))

    def test_no_0x82(self):
        self.assertEqual(self.req(0x82, bytes(191)), [])

    def test_chg_pwr_2byte_and_limit(self):
        f = self.one(0x40, (1000).to_bytes(2, 'little'))
        self.assertEqual((f.cmd, f.payload), (0x41, (1000).to_bytes(2, 'little')))
        self.assertEqual(self.req(0x40, (1601).to_bytes(2, 'little')), [])
        self.assertEqual(self.req(0x40, b'\x00' + (1000).to_bytes(2, 'little')), [])

    def test_print_4byte_without_target(self):
        f = self.one(0x84, (0x1F).to_bytes(4, 'little'))
        self.assertEqual((f.cmd, f.payload), (0x85, b'\x00'))
        self.assertEqual(self.eng.device.print_mask_app, 0x1F)
        f = self.one(0x86, b'\x00')
        self.assertEqual((f.cmd, f.payload), (0x87, (0x1F).to_bytes(4, 'little')))
        self.assertEqual(self.one(0x84, b'\x00\x01\x02').payload, b'\xFF')

    def test_overview_power_unit_0w1(self):
        p = self.one(0x07).payload
        expect = int(self.eng.device.bat_volt * self.eng.device.bat_curr / 1000)
        self.assertEqual(int.from_bytes(p[8:10], 'little', signed=True), expect)

    def test_cali_2byte(self):
        f = self.one(0x44, b'\x00')
        self.assertEqual((f.cmd, len(f.payload)), (0x45, 2))

    def test_switch_objects(self):
        f_dsg = self.one(0x01, bytes([0x02, 0x00]))
        self.assertEqual(f_dsg.payload, bytes([0x02, 0x00]))
        self.assertEqual(self.eng.device.dsg_mos_state, 1)
        self.assertEqual(self.eng.device.led_state, 6)
        f_chg = self.one(0x01, bytes([0x01, 0x00]))
        self.assertEqual(f_chg.payload, bytes([0x01, 0x00]))
        self.assertEqual(self.eng.device.chg_mos_state, 1)
        self.assertEqual(self.eng.device.usb_state, 6)
        self.assertEqual(self.req(0x01, bytes([0x09, 0x01])), [])

    def test_internal_overview_types(self):
        eng = BaikuSimulatorEngine(build_profile('bms', 'v1', link='internal'),
                                   VirtualDeviceState())
        eng.device.auto_tick_enabled = False
        eng.device.para_slots[0].err = 0x1234
        eng.device.mppt_rx_err_u16 = 0x00A5
        for t, length in ((0x00, 30), (0x01, 110), (0x02, 16)):
            raw = BaikuFrame(0x01, 0x07, 0, bytes([t])).encode()
            payload = _parse(eng.process_incoming_bytes(raw)[0]).payload
            self.assertEqual(len(payload), length)
            if t == 0x00:
                # 14B 头 + DevInfo[0](16B)，错误码在末尾 2 字节
                self.assertEqual(int.from_bytes(payload[28:30], 'little'), 0x1234)
            elif t == 0x02:
                # num=2 为 tMPPT_Rx.tParam（16B，同外部 0x0E 前 16 字节）
                self.assertEqual(int.from_bytes(payload[0:2], 'little'), eng.device.pv_volt * 10)
                self.assertEqual(int.from_bytes(payload[14:16], 'little'), 0x00A5)

    def test_0x1e_v1_bal_big_endian(self):
        self.eng.device.bal_state = 0x1234
        p = self.one(0x1D).payload
        self.assertEqual(p[27:29], bytes([0x12, 0x34]))

    def test_internal_app_info_64(self):
        eng = BaikuSimulatorEngine(build_profile('bms', 'v1', link='internal'),
                                   VirtualDeviceState())
        raw = BaikuFrame(0x01, 0xB2, 0, b'\x00\x00').encode()
        f = _parse(eng.process_incoming_bytes(raw)[0])
        self.assertEqual((f.cmd, len(f.payload)), (0xB3, 64))

    def test_external_app_info_silent(self):
        self.assertEqual(self.req(0xB2, b'\x00\x00'), [])


class TestBmsV1Slave(BmsLegacyBase):
    version = 'v1'
    role = 'slave'

    def test_lengths(self):
        expect = {0x07: 20, 0x09: 66, 0x0D: 26, 0x13: 32,
                  0x17: 21, 0x1B: 52, 0x1D: 78, 0xB0: 25,
                  0x80: 110, 0x8A: 87, 0x8C: 48}
        for cmd, length in expect.items():
            self.assertEqual(len(self.one(cmd).payload), length, f'0x{cmd:02X}')

    def test_response_addr_0xee(self):
        frames = self.req(0x07)
        self.assertEqual(frames[0].addr, 0xEE)
        # 兼容 0xEF 请求，但应答仍用 0xEE
        frames = self.req(0x07, addr=0xEF)
        self.assertEqual(frames[0].addr, 0xEE)

    def test_overview_s_semantics(self):
        p = self.one(0x07).payload
        self.assertEqual(p[6:8], p[4:6])                  # 汇总电流 = 本机电流
        self.assertEqual((p[13], p[14]),
                         (self.eng.device.chg_perm, self.eng.device.dsg_perm))
        self.assertAlmostEqual(struct.unpack('<f', p[16:20])[0],
                               self.eng.device.full_cap_ah * 10, places=3)

    def test_system_32_without_host_block(self):
        p = self.one(0x13).payload
        in_pwr, out_pwr, _ = self.eng.device.get_net_power()
        self.assertEqual(int.from_bytes(p[10:12], 'little'), out_pwr)
        self.assertEqual(int.from_bytes(p[12:14], 'little'), in_pwr)
        self.assertEqual(p[18], self.eng.device.sys_power_type)
        self.assertEqual(int.from_bytes(p[19:21], 'little'), self.eng.device.sys_err_code)
        self.assertEqual(p[21], self.eng.device.sys_state)
        self.assertEqual(len(p[22:]), 10)

    def test_para_task_21_with_self_id(self):
        self.eng.device.para_self_id = 7
        p = self.one(0x17).payload
        self.assertEqual(p[0], 2)                    # S 型 ParaWorkState_E = SLAVE
        self.assertEqual(p[1:5], b'\x00' * 4)
        self.assertEqual(p[5:9], b'\x00' * 4)
        self.assertEqual(p[9], 7)
        self.assertEqual(p[10], self.eng.device.para_dev_state)
        self.assertEqual(len(p[11:]), 10)

    def test_para_task_fixed_21_regardless_of_slaves(self):
        self.eng.device.set_para_online(12)
        self.assertEqual(len(self.one(0x17).payload), 21)

    def test_0x19_silent(self):
        self.assertEqual(self.req(0x19, b'\x00'), [])


class TestBmsV2Slave(BmsLegacyBase):
    version = 'v2'
    role = 'slave'

    def test_lengths(self):
        expect = {0x07: 21, 0x09: 65, 0x0D: 29, 0x13: 52,
                  0x17: 17, 0x1B: 57, 0x1D: 78, 0xB0: 27}
        for cmd, length in expect.items():
            self.assertEqual(len(self.one(cmd).payload), length, f'0x{cmd:02X}')

    def test_response_addr_0xef(self):
        self.assertEqual(self.one(0x07).addr, 0xEF)

    def test_para_task_17(self):
        self.eng.device.para_self_id = 3
        p = self.one(0x17).payload
        self.assertEqual(p[0], self.eng.device.para_dev_state)
        self.assertEqual(p[1], 2)                    # S 型 ParaWorkState_E = SLAVE
        self.assertEqual(p[2], 3)
        self.assertEqual(p[3:5], b'\x00' * 2)
        self.assertEqual(int.from_bytes(p[5:7], 'little'), 1800)
        self.assertEqual(len(p[7:]), 10)

    def test_para_task_fixed_17_regardless_of_slaves(self):
        self.eng.device.set_para_online(12)
        self.assertEqual(len(self.one(0x17).payload), 17)

    def test_0x19_silent(self):
        self.assertEqual(self.req(0x19, b'\x00'), [])

    def test_0x14_still_master_layout_until_sample(self):
        # V2 分册未给 S 型 0x14 字段表，暂按 M 型 52B 输出
        self.assertEqual(len(self.one(0x13).payload), 52)


class TestBmsSlavePush(BmsLegacyBase):
    version = 'v1'
    role = 'slave'

    def test_v1_slave_100ms_push(self):
        self.eng.profile.emulate_quirks = True
        self.one(0x17)
        self.assertEqual(self.poll(100.0), [])                 # 初始化首个截止点
        self.assertEqual(self.poll(100.05), [])
        frames = self.poll(100.11)
        self.assertEqual([f.cmd for f in frames], [0x18])
        self.assertEqual((frames[0].addr, len(frames[0].payload)), (0xEE, 21))
        self.assertEqual(self.poll(100.15), [])
        self.assertEqual([f.cmd for f in self.poll(100.22)], [0x18])

    def test_v1_slave_push_stops_on_other_cmd(self):
        self.eng.profile.emulate_quirks = True
        self.one(0x17)
        self.poll(100.0)
        self.one(0x07)
        self.assertEqual(self.poll(101.0), [])

    def test_no_push_without_quirks(self):
        self.one(0x17)
        self.assertEqual(self.poll(100.0), [])


class TestBmsV2Push(BmsLegacyBase):
    version = 'v2'

    def test_v2_master_250ms_push(self):
        self.eng.profile.emulate_quirks = True
        self.one(0x17)
        self.poll(100.0)
        frames = self.poll(100.26)
        self.assertEqual([f.cmd for f in frames], [0x18])
        self.assertEqual(len(frames[0].payload), 19 + 7)

    def test_v2_push_stops_on_other_cmd(self):
        self.eng.profile.emulate_quirks = True
        self.one(0x17)
        self.poll(100.0)
        self.one(0x07)
        self.assertEqual(self.poll(101.0), [])


class TestBmsVersionStrings(unittest.TestCase):
    def test_v1_v2_versions_are_profile_specific(self):
        for ver, want in (('v1', 'BMS_16S_M_V1_Ver_1'), ('v2', 'BMS_16S_M_V2_Ver_2')):
            eng = BaikuSimulatorEngine(build_profile('bms', ver), VirtualDeviceState())
            self.assertEqual(eng.device.bms_sw_ver, want)


class TestBmsV2SlavePush(BmsLegacyBase):
    version = 'v2'
    role = 'slave'

    def test_v2_slave_250ms_push(self):
        self.eng.profile.emulate_quirks = True
        self.one(0x17)
        self.poll(100.0)
        self.assertEqual(self.poll(100.20), [])
        frames = self.poll(100.26)
        self.assertEqual([f.cmd for f in frames], [0x18])
        self.assertEqual((frames[0].addr, len(frames[0].payload)), (0xEF, 17))


class TestBmsV1InternalQuirks(unittest.TestCase):
    def _engine(self, quirks: bool):
        eng = BaikuSimulatorEngine(build_profile('bms', 'v1', link='internal'),
                                   VirtualDeviceState())
        eng.device.auto_tick_enabled = False
        eng.profile.emulate_quirks = quirks
        return eng

    def test_double_switch_reply_in_quirks(self):
        eng = self._engine(True)
        raw = BaikuFrame(0x01, 0x01, 0, bytes([0x00, 0x01])).encode()
        frames = [_parse(b) for b in eng.process_incoming_bytes(raw)]
        self.assertEqual(len(frames), 2)
        self.assertEqual(frames[0].payload, frames[1].payload)

    def test_single_switch_reply_without_quirks(self):
        eng = self._engine(False)
        raw = BaikuFrame(0x01, 0x01, 0, bytes([0x00, 0x01])).encode()
        self.assertEqual(len(eng.process_incoming_bytes(raw)), 1)


class TestBmsSlaveProfile(unittest.TestCase):
    def test_v3_slave_rejected(self):
        with self.assertRaises(ValueError):
            build_profile('bms', 'v3', role='slave')

    def test_slave_internal_rejected(self):
        with self.assertRaises(ValueError):
            build_profile('bms', 'v2', role='slave', link='internal')

    def test_presets_include_slave(self):
        from app.simulator.profile import preset_profiles
        descs = [d for d, _ in preset_profiles()]
        self.assertTrue(any('BMS v1 SLAVE' in d for d in descs))
        self.assertTrue(any('BMS v2 SLAVE' in d for d in descs))
        self.assertFalse(any('BMS v3 SLAVE' in d for d in descs))


if __name__ == '__main__':
    unittest.main()
