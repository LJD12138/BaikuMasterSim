# -*- coding: utf-8 -*-
"""Host V1 / V1.1 历史版本载荷长度、静默规则与偏差测试"""

import unittest

from app.protocol.codec import BaikuFrame
from app.protocol.common import DevState, InOutState
from app.simulator.device import VirtualDeviceState
from app.simulator.engine import BaikuSimulatorEngine
from app.simulator.ota_manager import OTA_BOOT_WAIT_PROTO, OTA_IDLE
from app.simulator.profile import build_profile


def _parse(raw: bytes) -> BaikuFrame:
    from app.protocol.common import calc_checksum
    frame_len = raw[2]
    body = raw[3:3 + frame_len - 1]
    assert raw[-1] == calc_checksum(body)
    return BaikuFrame(raw[1], body[0], body[1], body[2:])


class HostLegacyBase(unittest.TestCase):
    version = 'v1'

    def setUp(self):
        self.eng = BaikuSimulatorEngine(build_profile('host', self.version),
                                        VirtualDeviceState())
        self.eng.device.auto_tick_enabled = False

    def req(self, cmd, payload=b'\x00', sn=0):
        raw = BaikuFrame(0xEF, cmd, sn, payload).encode()
        return [_parse(b) for b in self.eng.process_incoming_bytes(raw)]

    def one(self, cmd, payload=b'\x00'):
        frames = self.req(cmd, payload)
        self.assertEqual(len(frames), 1, f'0x{cmd:02X} 应回 1 帧')
        self.assertEqual(frames[0].addr, 0xEF)
        return frames[0]


class TestHostV1(HostLegacyBase):
    version = 'v1'

    def test_lengths(self):
        expect = {0x07: 14, 0x09: 140, 0x0B: 64, 0x0D: 35,
                  0x0F: 14, 0x11: 12, 0x13: 42}
        for cmd, length in expect.items():
            self.assertEqual(len(self.one(cmd).payload), length, f'0x{cmd:02X}')

    def test_switch_binary(self):
        f = self.one(0x01, bytes([0x01, 0x01]))
        self.assertEqual(f.payload, bytes([0x01, 1]))
        f = self.one(0x01, bytes([0x01, 0x00]))
        self.assertEqual(f.payload, bytes([0x01, 0]))

    def test_switch_0x05_echo_only(self):
        before = self.eng.device.dcac_chg_state
        f = self.one(0x01, bytes([0x05, 0x01]))
        self.assertEqual(f.payload, bytes([0x05, 1]))
        self.assertEqual(self.eng.device.dcac_chg_state, before)

    def test_chg_pwr_2byte_and_limit(self):
        f = self.one(0x40, (800).to_bytes(2, 'little'))
        self.assertEqual((f.cmd, len(f.payload)), (0x41, 2))
        self.assertEqual(self.req(0x40, (1601).to_bytes(2, 'little')), [])

    def test_cali_2byte(self):
        f = self.one(0x44, b'\x00')
        self.assertEqual((f.cmd, len(f.payload)), (0x45, 2))

    def test_mem_read_ignores_payload(self):
        self.assertEqual(len(self.one(0x80, b'').payload), 110)
        self.assertEqual(len(self.one(0x80, b'\x01\x02\x03').payload), 110)

    def test_mem_write_191(self):
        f = self.req(0x82, bytes(191))[0]
        self.assertEqual((f.cmd, f.payload), (0x83, b'\x00'))
        self.assertEqual(self.req(0x82, bytes(190))[0].payload, b'\xFF')

    def test_print_4byte(self):
        f = self.one(0x84, (0x1F).to_bytes(4, 'little'))
        self.assertEqual((f.cmd, f.payload), (0x85, b'\x00'))
        self.assertEqual(self.eng.device.print_mask_app, 0x1F)
        f = self.one(0x86, b'')
        self.assertEqual((f.cmd, len(f.payload)), (0x87, 4))

    def test_boot_param_104(self):
        self.assertEqual(len(self.one(0xA0, b'').payload), 104)
        self.assertEqual(self.req(0xA2, bytes(104))[0].payload, b'\x00')
        self.assertEqual(self.req(0xA2, bytes(103))[0].payload, b'\xFF')

    def test_app_info_63(self):
        f = self.one(0xB2, b'\x00\x00')
        self.assertEqual((f.cmd, len(f.payload)), (0xB3, 63))

    def test_sys_set_object_range(self):
        # V1 BMS 对象由 BMS 侧处理，Host 不回 0x89；0x03 不支持，静默
        self.assertEqual(self.req(0x88, bytes([0x02]) + bytes(4)), [])
        self.assertEqual(self.req(0x88, bytes([0x03]) + bytes(4)), [])

    def test_sys_set_host_upgrade_enters_boot(self):
        f = self.one(0x88, bytes([0x01]) + (0xAAAAAAAA).to_bytes(4, 'little'))
        self.assertEqual((f.cmd, f.payload), (0x89, b'\x00'))
        self.assertEqual(self.eng.device.sys_state, DevState.OTA)
        self.assertEqual(self.eng.ota.state, OTA_BOOT_WAIT_PROTO)
        self.assertEqual(self.one(0x07).payload[0], 8)      # V1 升级态编码为 8

    def test_sys_set_init_and_app_param_no_boot(self):
        for cmd in (0x88888888, 0xEFEFFEFE):
            f = self.one(0x88, bytes([0x01]) + cmd.to_bytes(4, 'little'))
            self.assertEqual((f.cmd, f.payload), (0x89, b'\x00'))
            self.assertEqual(self.eng.ota.state, OTA_IDLE)
            self.assertEqual(self.eng.device.sys_state, DevState.WORK)

    def test_sys_set_other_values_boot(self):
        for cmd in (0x99999999, 0xAAAABBBB, 0xBBBBCCCC, 0x12345678):
            f = self.one(0x88, bytes([0x01]) + cmd.to_bytes(4, 'little'))
            self.assertEqual((f.cmd, f.payload), (0x89, b'\x00'))
            self.assertEqual(self.eng.ota.state, OTA_BOOT_WAIT_PROTO)
            self.assertEqual(self.eng.device.sys_state, DevState.OTA)

    def test_sys_set_writes_boot_cmd(self):
        self.one(0x88, bytes([0x01]) + (0xAAAABBBB).to_bytes(4, 'little'))
        p = self.one(0xA0, b'').payload
        self.assertEqual(int.from_bytes(p[96:100], 'little'), 0xAAAABBBB)

    def test_sys_set_init_finish_clears_boot_fault(self):
        self.eng.device.boot_app_fault_cnt = 3
        self.one(0x88, bytes([0x01]) + (0x88888888).to_bytes(4, 'little'))
        p = self.one(0xA0, b'').payload
        self.assertEqual(p[100], 2)                     # eAppState AS_OK
        self.assertEqual(p[101], 0)                     # ucAppFaultCnt 清零

    def test_sys_set_bms_upgrade_links_state_without_reply(self):
        self.assertEqual(
            self.req(0x88, bytes([0x02]) + (0xAAAAAAAA).to_bytes(4, 'little')), [])
        self.assertEqual(self.eng.device.bms_state, DevState.OTA)
        self.assertEqual(self.eng.device.sys_state, DevState.WORK)
        self.assertEqual(self.eng.ota.state, OTA_IDLE)
        self.assertEqual(self.one(0x09).payload[0], 8)      # V1 0x0A BMS 升级态编码

    def test_sys_set_bms_init_finish_restores_work(self):
        self.eng.device.bms_state = DevState.OTA
        self.assertEqual(
            self.req(0x88, bytes([0x02]) + (0x88888888).to_bytes(4, 'little')), [])
        self.assertEqual(self.eng.device.bms_state, DevState.WORK)

    def test_sys_set_bad_length_returns_ff(self):
        f = self.req(0x88, b'\x01\xAA')[0]
        self.assertEqual((f.cmd, f.payload), (0x89, b'\xFF'))

    def test_undefined_commands_silent(self):
        for cmd in (0x03, 0x05, 0xD4, 0x8A):
            self.assertEqual(self.req(cmd), [], f'0x{cmd:02X} 应静默')

    def test_field_units(self):
        p = self.one(0x0B).payload
        # 输入电压单位 1V，温度 0.1℃
        self.assertEqual(int.from_bytes(p[20:22], 'little'),
                         self.eng.device.ac_in_volt // 10)
        self.assertEqual(int.from_bytes(p[40:42], 'little', signed=True),
                         self.eng.device.dcac_temp_max * 10)


class TestHostV11(HostLegacyBase):
    version = 'v1.1'

    def test_lengths(self):
        expect = {0x07: 14, 0x09: 57, 0x0B: 67, 0x0D: 44,
                  0x0F: 19, 0x11: 18, 0x13: 41}
        for cmd, length in expect.items():
            self.assertEqual(len(self.one(cmd).payload), length, f'0x{cmd:02X}')

    def test_switch_0x05_applies_action(self):
        f = self.one(0x01, bytes([0x05, 0x01]))
        self.assertEqual(f.payload, bytes([0x05, 1]))
        self.assertEqual(self.eng.device.dcac_chg_state, InOutState.WORK)

    def test_sys_set_init_and_app_param_no_boot(self):
        for cmd in (0x88888888, 0xEFEFFEFE):
            f = self.one(0x88, bytes([0x01]) + cmd.to_bytes(4, 'little'))
            self.assertEqual((f.cmd, f.payload), (0x89, b'\x00'))
            self.assertEqual(self.eng.ota.state, OTA_IDLE)
            self.assertEqual(self.eng.device.sys_state, DevState.WORK)

    def test_sys_set_other_values_boot(self):
        for cmd in (0x99999999, 0xAAAABBBB, 0xBBBBCCCC, 0x12345678):
            f = self.one(0x88, bytes([0x01]) + cmd.to_bytes(4, 'little'))
            self.assertEqual((f.cmd, f.payload), (0x89, b'\x00'))
            self.assertEqual(self.eng.ota.state, OTA_BOOT_WAIT_PROTO)
            self.assertEqual(self.eng.device.sys_state, DevState.OTA)

    def test_sys_set_writes_boot_cmd(self):
        self.one(0x88, bytes([0x01]) + (0xAAAABBBB).to_bytes(4, 'little'))
        self.assertEqual(self.eng.device.boot_cmd, 0xAAAABBBB)

    def test_chg_pwr_3byte(self):
        f = self.one(0x40, bytes([0x00]) + (800).to_bytes(2, 'little'))
        self.assertEqual((f.cmd, len(f.payload)), (0x41, 3))
        self.assertEqual(self.eng.device.mppt_chg_pwr_set, 800)

    def test_cali_no_response(self):
        self.assertEqual(self.req(0x44, b'\x00'), [])

    def test_version_string_57(self):
        f = self.one(0x80, bytes([0x00, 0x00, 0x01]))
        self.assertEqual(len(f.payload), 57)
        self.assertEqual(self.req(0x80, bytes([0x00, 0x00, 0x00])), [])

    def test_mem_write_187(self):
        self.assertEqual(self.req(0x82, bytes(187))[0].payload, b'\x00')
        self.assertEqual(self.req(0x82, bytes(186))[0].payload, b'\xFF')

    def test_deleted_commands_silent(self):
        for cmd, payload in ((0xA0, b''), (0xA2, bytes(104)), (0xB2, b'\x00\x00')):
            self.assertEqual(self.req(cmd, payload), [], f'0x{cmd:02X} 应静默')

    def test_mppt_output_zero(self):
        p = self.one(0x0D).payload
        self.assertEqual(int.from_bytes(p[24:30], 'little'), 0)

    def test_bus_volt_zero_and_chg_pwr_offsets(self):
        self.eng.device.mppt_chg_pwr_set = 600
        self.eng.device.dcac_chg_pwr_set = 1200
        p = self.one(0x13).payload
        # 01_Host分册_V1.1 §9：偏移 8~11（0-based 7..10）为充电功率设置，偏移 24~27（0-based 23..26）为电池电压极值(固定0)
        self.assertEqual(int.from_bytes(p[7:9], 'little'), 600)
        self.assertEqual(int.from_bytes(p[9:11], 'little'), 1200)
        self.assertEqual(int.from_bytes(p[23:27], 'little'), 0)

    def test_sys_set_host_upgrade_enters_boot(self):
        f = self.one(0x88, bytes([0x01]) + (0xAAAAAAAA).to_bytes(4, 'little'))
        self.assertEqual((f.cmd, f.payload), (0x89, b'\x00'))
        self.assertEqual(self.eng.device.sys_state, DevState.OTA)
        self.assertEqual(self.eng.ota.state, OTA_BOOT_WAIT_PROTO)
        self.assertEqual(self.one(0x07).payload[0], DevState.OTA)

    def test_sys_set_bms_upgrade_no_action_no_reply(self):
        # G2003 的 BMS 发送接口为空实现：BMS 不进入升级、无 0x89
        self.assertEqual(
            self.req(0x88, bytes([0x02]) + (0xAAAAAAAA).to_bytes(4, 'little')), [])
        self.assertEqual(self.eng.device.bms_state, DevState.WORK)
        self.assertEqual(self.eng.device.sys_state, DevState.WORK)
        self.assertEqual(self.eng.ota.state, OTA_IDLE)
        self.assertEqual(self.one(0x09).payload[0], DevState.WORK)

    def test_sys_set_bad_length_returns_ff(self):
        f = self.req(0x88, b'\x01\xAA')[0]
        self.assertEqual((f.cmd, f.payload), (0x89, b'\xFF'))


if __name__ == '__main__':
    unittest.main()
