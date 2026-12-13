# -*- coding: utf-8 -*-
"""BMS V3 双链路载荷长度、静默规则、记忆参数、SOX/HPPC/均衡调试测试"""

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


class BmsBase(unittest.TestCase):
    link = 'external'

    def setUp(self):
        self.eng = BaikuSimulatorEngine(build_profile('bms', 'v3', link=self.link),
                                        VirtualDeviceState())
        self.eng.device.auto_tick_enabled = False

    def req(self, cmd, payload=b'', sn=0):
        raw = BaikuFrame(0x10, cmd, sn, payload).encode()
        return [_parse(b) for b in self.eng.process_incoming_bytes(raw)]

    def poll(self, advance=0.0):
        return [_parse(b) for b in self.eng.poll_async_packets(time.monotonic() + advance)]


class TestExternalLengths(BmsBase):
    def one(self, cmd, payload=b''):
        frames = self.req(cmd, payload)
        self.assertEqual(len(frames), 1, f'0x{cmd:02X} 应回 1 帧')
        self.assertEqual(frames[0].addr, 0xEF)
        return frames[0]

    def test_overview_21(self):
        self.assertEqual(len(self.one(0x07, b'\x00').payload), 21)

    def test_bms_param_v1_65_v2_56(self):
        self.assertEqual(len(self.one(0x09, b'\x00').payload), 65)
        self.assertEqual(len(self.one(0x09, b'\x02').payload), 56)

    def test_mppt_29(self):
        self.assertEqual(len(self.one(0x0D, b'\x00').payload), 29)

    def test_system_52(self):
        self.assertEqual(len(self.one(0x13, b'\x00').payload), 52)

    def test_para_task_19_plus_7n(self):
        self.assertEqual(len(self.one(0x17, b'\x00').payload), 19 + 7)

    def test_para_record_37(self):
        self.assertEqual(len(self.one(0x19, b'\x00').payload), 37)

    def test_afe_task_57(self):
        self.assertEqual(len(self.one(0x1B, b'\x00').payload), 57)

    def test_afe_regs_78(self):
        self.assertEqual(len(self.one(0x1D, b'\x00').payload), 78)

    def test_chg_pwr_3(self):
        f = self.one(0x40, b'\x00' + (1000).to_bytes(2, 'little'))
        self.assertEqual((f.cmd, len(f.payload)), (0x41, 3))

    def test_cali_3(self):
        f = self.one(0x44, b'\x00')
        self.assertEqual((f.cmd, len(f.payload)), (0x45, 3))

    def test_test_param_27(self):
        self.assertEqual(len(self.one(0xB0, b'\x00').payload), 27)

    def test_switch_mos_inout_state(self):
        f = self.one(0x01, bytes([0x0A, 0x00]))
        self.assertEqual((f.payload[0], f.payload[1]), (0x0A, 1))     # 关闭 -> InOutState.OFF

    def test_switch_system_devstate(self):
        f = self.one(0x01, bytes([0x00, 0x01]))
        self.assertEqual(f.payload[1], 6)                            # DevState.WORK


class TestExternalSilence(BmsBase):
    def assertSilent(self, cmd, payload=b''):
        self.assertEqual(self.req(cmd, payload), [], f'0x{cmd:02X} 应静默')

    def test_heartbeat(self):
        self.assertSilent(0x00, b'\x00')

    def test_switch_invalid(self):
        self.assertSilent(0x01, b'\x00')
        self.assertSilent(0x01, bytes([0x02, 0x01]))
        self.assertSilent(0x01, bytes([0x0A, 0x05]))

    def test_chg_pwr_over_1600(self):
        self.assertSilent(0x40, b'\x00' + (1601).to_bytes(2, 'little'))
        self.assertSilent(0x40, b'\x01' + (1000).to_bytes(2, 'little'))

    def test_rtc_sync_silent(self):
        self.assertSilent(0x44, bytes([0x01, 0, 0, 12, 4, 1, 1, 26]))

    def test_para_record_out_of_range(self):
        self.assertSilent(0x19, b'\x10')

    def test_sys_set_invalid_object(self):
        self.assertSilent(0x88, bytes([0x05]) + (0xAAAAAAAA).to_bytes(4, 'little'))

    def test_sys_set_bad_length_returns_ff(self):
        frames = self.req(0x88, b'\x02\xAA\xAA')
        self.assertEqual((frames[0].cmd, frames[0].payload), (0x89, b'\xFF'))


class TestInternalLink(BmsBase):
    link = 'internal'

    def one(self, cmd, payload=b''):
        frames = self.req(cmd, payload)
        self.assertEqual(len(frames), 1, f'0x{cmd:02X} 应回 1 帧')
        self.assertEqual(frames[0].addr, 0x20)
        return frames[0]

    def test_overview_37_and_137(self):
        self.assertEqual(len(self.one(0x07, b'\x10').payload), 37)
        self.assertEqual(len(self.one(0x07, b'\x11').payload), 137)

    def test_legacy_types_silent(self):
        for t in (0x00, 0x01, 0x02):
            self.assertEqual(self.req(0x07, bytes([t])), [])

    def test_external_only_commands_silent(self):
        for cmd in (0x09, 0x0D, 0x13, 0xB0, 0xD0, 0xD2, 0xD6):
            self.assertEqual(self.req(cmd, b'\x00'), [], f'0x{cmd:02X} 内部链路应静默')

    def test_switch_only_system(self):
        self.assertEqual(len(self.req(0x01, bytes([0x00, 0x01]))), 1)
        self.assertEqual(self.req(0x01, bytes([0x0A, 0x01])), [])

    def test_sys_set_requires_obj_02(self):
        self.assertEqual(self.req(0x88, bytes([0x00]) + (0xAAAAAAAA).to_bytes(4, 'little')), [])
        self.assertEqual(len(self.req(0x88, bytes([0x02]) + (0xAAAAAAAA).to_bytes(4, 'little'))), 1)

    def test_charge_request_silent(self):
        self.assertEqual(self.req(0x90, b'\x00'), [])

    def test_ota_internal_0xc9_progress_report(self):
        self.req(0xC2, bytes([0x02, 0x10, 0x00]))
        self.req(0xC5, b'\xAA' * 16, sn=1)
        frames = self.poll(advance=1.1)
        c9 = [f for f in frames if f.cmd == 0xC9]
        self.assertEqual(len(c9), 1)
        self.assertEqual(c9[0].addr, 0x20)
        self.assertEqual(c9[0].payload, (1).to_bytes(2, 'little') + (16).to_bytes(2, 'little'))


class TestBmsMemory(BmsBase):
    def test_version_string_profile_specific(self):
        self.assertEqual(self.eng.device.bms_sw_ver, 'BMS_16S_M_V3_Ver_3')
        self.assertEqual(self.eng.device.bms_hw_ver, 'BMS_16S_M_V3_HW_1_0')

    def test_read_sys_9(self):
        f = self.req(0x80, bytes([0x02, 0x00, 0x00]))[0]
        self.assertEqual(f.payload[:3], bytes([0x02, 0x00, 0x00]))
        self.assertEqual(len(f.payload), 3 + 9)

    def test_read_all_declared_items(self):
        expect = {(0x00, 0x00): 9, (0x00, 0x02): 108, (0x00, 0x03): 112,
                  (0x01, 0x00): 48, (0x06, 0x00): 89, (0x07, 0x00): 22,
                  (0x07, 0x01): 213, (0x07, 0x02): 192, (0x07, 0x03): 156,
                  (0x07, 0x04): 16, (0x08, 0x00): 240}
        for (obj, item), length in expect.items():
            frames = self.req(0x80, bytes([0x02, obj, item]))
            self.assertEqual(len(frames), 1, f'{obj:02X}/{item:02X}')
            self.assertEqual(len(frames[0].payload), 3 + length, f'{obj:02X}/{item:02X}')

    def test_write_ok_returns_01(self):
        data = bytes(8) + b'\x00'
        f = self.req(0x82, bytes([0x02, 0x00, 0x00]) + data)[0]
        self.assertEqual((f.cmd, f.payload), (0x83, b'\x01'))
        self.assertFalse(self.eng.device.log_lock)
        f2 = self.req(0x82, bytes([0x02, 0x00, 0x00]) + bytes(8) + b'\x01')[0]
        self.assertEqual(f2.payload, b'\x01')
        self.assertTrue(self.eng.device.log_lock)

    def test_write_readonly_returns_fd(self):
        f = self.req(0x82, bytes([0x02, 0x00, 0x02]) + bytes(108))[0]
        self.assertEqual(f.payload, b'\xFD')

    def test_write_bad_len_returns_fc(self):
        f = self.req(0x82, bytes([0x02, 0x00, 0x00]) + bytes(5))[0]
        self.assertEqual(f.payload, b'\xFC')

    def test_unknown_module_returns_fe(self):
        f = self.req(0x80, bytes([0x05, 0x00, 0x00]))[0]
        self.assertEqual(f.payload, b'\xFE')

    def test_unknown_item_returns_fd(self):
        f = self.req(0x80, bytes([0x02, 0x05, 0x09]))[0]
        self.assertEqual(f.payload, b'\xFD')

    def test_bms_boot_and_app_param_use_bms_ver_dynamically(self):
        self.eng.device.bms_sw_ver = 'BMS_CUSTOM_VER_9'
        f_boot = self.req(0x80, bytes([0x02, 0x00, 0x02]))[0]
        f_app = self.req(0x80, bytes([0x02, 0x00, 0x03]))[0]
        self.assertTrue(f_boot.payload[3:35].startswith(b'BMS_CUSTOM_VER_9\x00'))
        self.assertTrue(f_app.payload[3:35].startswith(b'BMS_CUSTOM_VER_9\x00'))


class TestSoxStream(BmsBase):
    def test_set_stream(self):
        f = self.req(0xD0, bytes([0x00, 0xFA, 0x00, 0x04]))[0]
        self.assertEqual((f.cmd, len(f.payload)), (0xD1, 4))
        self.assertEqual(f.payload, bytes([0x00, 0x00, 0xFA, 0x00]))

    def test_set_stream_bad_len(self):
        f = self.req(0xD0, bytes([0x00, 0xFA]))[0]
        self.assertEqual(f.payload[1], 0xFE)          # -2

    def test_unknown_op(self):
        f = self.req(0xD0, bytes([0x09]))[0]
        self.assertEqual(f.payload[1], 0xF6)          # -10

    def test_empty_payload(self):
        f = self.req(0xD0, b'')[0]
        self.assertEqual((f.payload[0], f.payload[1]), (0xFF, 0xFF))

    def test_boot_snapshot_four_fragments(self):
        f = self.req(0xD0, bytes([0x01]))[0]
        self.assertEqual(f.cmd, 0xD1)
        frames = self.poll(advance=1.0)
        self.assertEqual(len(frames), 4)
        self.assertTrue(all(f.cmd == 0xD8 for f in frames))
        self.assertEqual(len(frames[0].payload), 14 + 4 + 196 + 2)

    def test_periodic_telemetry_types(self):
        self.req(0xD0, bytes([0x00, 0xFB, 0x00, 0x04]))
        frames = []
        for i in range(5):                       # 见证流按 N 步降频，需多个算法步
            frames.extend(self.poll(advance=5.0 + i))
        types = {f.payload[1] for f in frames}
        self.assertIn(0x01, types)
        self.assertIn(0x02, types)
        self.assertIn(0x06, types)
        self.assertIn(0x08, types)
        self.assertIn(0x05, types)

    def test_internal_link_no_stream(self):
        eng = BaikuSimulatorEngine(build_profile('bms', 'v3', link='internal'),
                                   VirtualDeviceState())
        raw = BaikuFrame(0x10, 0xD0, 0, bytes([0x00, 0xFA, 0x00, 0x04])).encode()
        self.assertEqual(eng.process_incoming_bytes(raw), [])

    def test_witness_throttled_by_step_period(self):
        self.req(0xD0, bytes([0x00, 0x80, 0x00, 0x04]))  # 仅开启 TYPE_WITNESS
        base = time.monotonic() + 10.0
        # 5ms 高频轮询 20 次（总跨度 0.095s < 0.20s）不应频繁递增 step_count 或触发见证帧
        witness_fast = []
        for i in range(20):
            for raw in self.eng.poll_async_packets(base + i * 0.005):
                f = _parse(raw)
                if f.cmd == 0xD8 and f.payload[1] == 0x08:
                    witness_fast.append(f)
        self.assertEqual(self.eng.sox.step_count, 1)
        self.assertEqual(witness_fast, [])
        # 再推进 3 个算法步（每步 0.25s >= PERIOD_STEP_S），第 4 步触发 1 帧见证
        witness_stepped = []
        for k in range(1, 4):
            for raw in self.eng.poll_async_packets(base + k * 0.25):
                f = _parse(raw)
                if f.cmd == 0xD8 and f.payload[1] == 0x08:
                    witness_stepped.append(f)
        self.assertEqual(self.eng.sox.step_count, 4)
        self.assertEqual(len(witness_stepped), 1)


class TestHppcCalib(BmsBase):
    def setUp(self):
        super().setUp()
        self.eng.device.bat_curr = 0          # 标定要求 |I| <= 1.00A

    def test_enter_calib(self):
        f = self.req(0xD2, bytes([0x00, 0x01]) + (0x48505043).to_bytes(4, 'little'))[0]
        self.assertEqual((f.cmd, len(f.payload)), (0xD3, 4))
        self.assertEqual(f.payload[1], 0)
        self.assertEqual(f.payload[2], 1)             # STANDBY_OPEN

    def test_bad_magic(self):
        f = self.req(0xD2, bytes([0x00, 0x01]) + (0x12345678).to_bytes(4, 'little'))[0]
        self.assertEqual(f.payload[1], 0xFD)          # -3

    def test_step_requires_mode(self):
        step = bytes([0x01]) + (1).to_bytes(2, 'little') + bytes([1]) + \
            (1000).to_bytes(4, 'little') + (10).to_bytes(4, 'little') + \
            (2800).to_bytes(2, 'little') + (3600).to_bytes(2, 'little') + \
            (0).to_bytes(2, 'little', signed=True) + (60).to_bytes(2, 'little', signed=True) + \
            (0).to_bytes(2, 'little', signed=True) + bytes([0])
        f = self.req(0xD2, step)[0]
        self.assertEqual(f.payload[1], 0xFC)          # -4 未进入标定

    def test_step_single_side_rejected(self):
        self.req(0xD2, bytes([0x00, 0x01]) + (0x48505043).to_bytes(4, 'little'))
        step = bytes([0x01]) + (1).to_bytes(2, 'little') + bytes([2]) + \
            (1000).to_bytes(4, 'little') + (10).to_bytes(4, 'little') + \
            (2800).to_bytes(2, 'little') + (3600).to_bytes(2, 'little') + \
            (0).to_bytes(2, 'little', signed=True) + (60).to_bytes(2, 'little', signed=True) + \
            (0).to_bytes(2, 'little', signed=True) + bytes([0])
        f = self.req(0xD2, step)[0]
        self.assertEqual(f.payload[1], 0xF9)          # -7 背靠背单边

    def test_abort_reports_host_abort(self):
        self.req(0xD2, bytes([0x00, 0x01]) + (0x48505043).to_bytes(4, 'little'))
        f = self.req(0xD2, bytes([0x02]))[0]
        self.assertEqual(f.payload[:4], bytes([0x02, 0x00, 0x01, 0x08]))

    def test_keepalive_timeout_locks(self):
        self.req(0xD2, bytes([0x00, 0x01]) + (0x48505043).to_bytes(4, 'little'))
        self.eng.calib.keepalive_ts -= 6.0
        self.eng.poll_async_packets(time.monotonic())
        self.assertEqual(self.eng.calib.state, 3)     # SAFE_LOCKED

    def test_0x09_v2_refreshes_keepalive(self):
        self.req(0xD2, bytes([0x00, 0x01]) + (0x48505043).to_bytes(4, 'little'))
        self.eng.calib.keepalive_ts -= 4.5
        self.req(0x09, b'\x02')
        self.eng.poll_async_packets(time.monotonic())
        self.assertEqual(self.eng.calib.state, 1)     # 仍保持 STANDBY_OPEN

    def test_calib_blocks_bare_mos_switch(self):
        self.req(0xD2, bytes([0x00, 0x01]) + (0x48505043).to_bytes(4, 'little'))
        for obj in (0x08, 0x0A, 0x0B):
            self.assertEqual(self.req(0x01, bytes([obj, 0x00])), [])

    def test_calib_abort_emits_sox_event(self):
        self.req(0xD0, bytes([0x00, 0x08, 0x00, 0x04]))    # 仅开启 TYPE_EVENT (bit3)
        self.req(0xD2, bytes([0x00, 0x01]) + (0x48505043).to_bytes(4, 'little'))
        self.req(0xD2, bytes([0x02]))
        frames = self.poll()
        self.assertTrue(any(f.cmd == 0xD8 and f.payload[1] == 0x04 for f in frames))


class TestBalanceDebug(BmsBase):
    def test_status_102(self):
        f = self.req(0xD6, bytes([0x00]))[0]
        self.assertEqual((f.cmd, len(f.payload)), (0xD7, 102))

    def test_ctrl_manual_ok(self):
        payload = bytes([0x01, 0x02]) + (0x42414C44).to_bytes(4, 'little') + \
            (0x5555).to_bytes(2, 'little') + (600).to_bytes(2, 'little')
        f = self.req(0xD6, payload)[0]
        self.assertEqual(len(f.payload), 6)
        self.assertEqual(f.payload[:2], bytes([0x01, 0x00]))
        self.assertEqual(f.payload[4:6], (0x5555).to_bytes(2, 'little'))

    def test_ctrl_mask_too_many(self):
        payload = bytes([0x01, 0x02]) + (0x42414C44).to_bytes(4, 'little') + \
            (0xFFFF).to_bytes(2, 'little') + (600).to_bytes(2, 'little')
        f = self.req(0xD6, payload)[0]
        self.assertEqual(f.payload[1], 0xF9)          # -7

    def test_ctrl_bad_magic(self):
        payload = bytes([0x01, 0x00]) + (0).to_bytes(4, 'little') + bytes(4)
        f = self.req(0xD6, payload)[0]
        self.assertEqual(f.payload[1], 0xFD)          # -3

    def test_unknown_subcmd(self):
        f = self.req(0xD6, bytes([0x09]))[0]
        self.assertEqual(f.payload, bytes([0x09, 0xFE]))

    def test_bad_length(self):
        f = self.req(0xD6, bytes([0x01, 0x02]))[0]
        self.assertEqual(f.payload, bytes([0x01, 0xFF]))

    def test_disabled_silent(self):
        eng = BaikuSimulatorEngine(build_profile('bms', 'v3', bal_dbg_enabled=False),
                                   VirtualDeviceState())
        raw = BaikuFrame(0x10, 0xD6, 0, b'\x00').encode()
        self.assertEqual(eng.process_incoming_bytes(raw), [])

    def test_manual_syncs_bal_state_and_force_off_clears_target(self):
        payload = bytes([0x01, 0x02]) + (0x42414C44).to_bytes(4, 'little') + \
            (0x0055).to_bytes(2, 'little') + (600).to_bytes(2, 'little')
        self.req(0xD6, payload)
        self.assertEqual(self.eng.device.bal_state, 0x0055)
        reg = self.req(0x1D, b'\x00')[0].payload
        self.assertEqual(int.from_bytes(reg[27:29], 'little'), 0x0055)
        # 强制关闭后 target_mask / hw_mask 均为 0
        off = bytes([0x01, 0x03]) + (0x42414C44).to_bytes(4, 'little') + bytes(4)
        self.req(0xD6, off)
        self.assertEqual(self.eng.device.bal_state, 0)
        snap = self.req(0xD6, b'\x00')[0].payload
        self.assertEqual(int.from_bytes(snap[10:12], 'little'), 0)    # target_mask
        self.assertEqual(int.from_bytes(snap[12:14], 'little'), 0)    # hw_mask

    def test_keepalive_30s_expires_back_to_auto(self):
        payload = bytes([0x01, 0x02]) + (0x42414C44).to_bytes(4, 'little') + \
            (0x0003).to_bytes(2, 'little') + (600).to_bytes(2, 'little')
        self.req(0xD6, payload)
        self.eng.balance.last_status_ts -= 31.0
        self.eng.poll_async_packets(time.monotonic())
        self.assertEqual(self.eng.balance.ctrl_mode, 0)
        self.assertEqual(self.eng.device.bal_state, 0)

    def test_blocked_during_calib(self):
        self.eng.device.bat_curr = 0
        self.req(0xD2, bytes([0x00, 0x01]) + (0x48505043).to_bytes(4, 'little'))
        payload = bytes([0x01, 0x02]) + (0x42414C44).to_bytes(4, 'little') + \
            (0x0003).to_bytes(2, 'little') + (600).to_bytes(2, 'little')
        f = self.req(0xD6, payload)[0]
        self.assertEqual(f.payload[1], 0xFC)          # -4 标定中禁止均衡调试


class TestFieldOffsets(BmsBase):
    """关键字段偏移回归：电压 0.01V、SOC 位置易错"""

    def test_overview_fields(self):
        p = self.req(0x07, b'\x00')[0].payload
        self.assertEqual(int.from_bytes(p[2:4], 'little'), self.eng.device.bat_volt)
        self.assertEqual(int.from_bytes(p[4:6], 'little', signed=True),
                         self.eng.device.bat_curr)
        self.assertEqual(p[15], self.eng.device.soc)

    def test_system_0x14_bms_perm_encoding(self):
        self.eng.device.chg_channel = 2
        self.eng.device.dsg_perm = 1
        p = self.req(0x13, b'\x00')[0].payload
        self.assertEqual(p[3], 0x06)                      # bit0~1=2(充MOS) | bit2=1(放许可)

    def test_subsystems_echo_request_sn(self):
        self.assertEqual(self.req(0xD0, bytes([0x00, 0x00, 0x00, 0x04]), sn=7)[0].sn, 7)
        self.assertEqual(self.req(0xD4, b'\x00', sn=9)[0].sn, 9)
        self.assertEqual(self.req(0xD6, b'\x00', sn=11)[0].sn, 11)

    def test_v1_soc_offset(self):
        p = self.req(0x09, b'\x00')[0].payload
        self.assertEqual(int.from_bytes(p[18:20], 'little'), self.eng.device.soc)
        self.assertEqual(int.from_bytes(p[10:12], 'little'), self.eng.device.bat_volt)

    def test_v2_soc_offset(self):
        p = self.req(0x09, b'\x02')[0].payload
        self.assertEqual(int.from_bytes(p[24:26], 'little'), self.eng.device.soc)
        self.assertEqual(int.from_bytes(p[8:10], 'little'), self.eng.device.bat_volt)

    def test_internal_overview_fields(self):
        eng = BaikuSimulatorEngine(build_profile('bms', 'v3', link='internal'),
                                   VirtualDeviceState())
        eng.device.auto_tick_enabled = False
        raw = BaikuFrame(0x10, 0x07, 0, b'\x11').encode()
        p = _parse(eng.process_incoming_bytes(raw)[0]).payload
        self.assertEqual(p[0], 0x11)
        self.assertEqual(int.from_bytes(p[1:3], 'little'), eng.device.soc)


class TestBmsFaultAndLog(BmsBase):
    def test_fault_reaches_v1_payload(self):
        self.eng.inject_fault('bms_fault', True)
        p = self.req(0x09, b'\x00')[0].payload
        self.assertNotEqual(int.from_bytes(p[1:5], 'little'), 0)

    def test_fault_reaches_v2_payload(self):
        self.eng.inject_fault('bms_fault', True)
        p = self.req(0x09, b'\x02')[0].payload
        self.assertNotEqual(int.from_bytes(p[4:8], 'little'), 0)

    def test_text_log_raw_stream(self):
        out = self.eng.process_incoming_bytes(BaikuFrame(0x10, 0xB2, 0, b'\x00').encode())
        self.assertEqual(len(out), 1)
        self.assertFalse(out[0].startswith(b'\xAA'))

    def test_batch_log_stream(self):
        self.req(0xD0, bytes([0x00, 0x00, 0x00, 0x04]))     # 先关闭 0xD8 遥测
        self.req(0x8A, b'\x5A')
        self.assertEqual(self.req(0xB4, b'\xFF\xFF'), [])
        frames = self.poll(advance=1.0)
        self.assertTrue(all(f.cmd == 0xB5 for f in frames))
        self.assertEqual(frames[-1].payload, b'')

    def test_reset_bad_key_silent(self):
        self.assertEqual(self.req(0xB8, b'\x00'), [])

    def test_print_boot_object_deviation(self):
        f = self.req(0x84, bytes([0x01, 0xFF, 0xFF, 0xFF, 0xFF]))[0]
        self.assertEqual((f.cmd, f.payload), (0x85, b'\xFF'))

    def test_multiple_bms_faults_stack_and_clear_independently(self):
        d = self.eng.device
        self.eng.inject_fault('bms_fault', True)
        self.eng.inject_fault('cell_ov', True)
        self.eng.inject_fault('cell_uv', True)
        self.assertEqual(d.bms_ext_err_u32, 0x00030001)
        self.assertEqual(d.bms_host_err_u32, 0x00000003)

        self.eng.inject_fault('cell_uv', False)
        self.assertEqual(d.bms_ext_err_u32, 0x00020001)
        self.eng.inject_fault('cell_ov', False)
        self.assertEqual(d.bms_ext_err_u32, 0x00020001)
        self.eng.inject_fault('bms_fault', False)
        self.assertEqual(d.bms_ext_err_u32, 0)
        self.assertEqual(d.bms_host_err_u32, 0)
        self.assertEqual(d.chg_perm, 1)

    def test_sys_ot_disable_restores_temperature(self):
        d = self.eng.device
        self.eng.inject_fault('sys_ot', True)
        self.assertEqual(d.sys_temp_max, 68)
        self.eng.inject_fault('sys_ot', False)
        self.assertEqual(d.sys_err_code, 0)
        self.assertEqual(d.sys_temp_max, 36)


class TestBmsV3Quirks(BmsBase):
    def setUp(self):
        super().setUp()
        self.eng.profile.emulate_quirks = True

    def test_c2_without_boot_returns_empty_c3(self):
        frames = self.req(0xC2, bytes([0x02, 0x0A, 0x00]))
        self.assertEqual([(f.cmd, f.payload) for f in frames], [(0xC3, b'')])

    def test_c2_after_boot_returns_c3_and_c4(self):
        self.req(0x88, bytes([0x02]) + (0xAAAAAAAA).to_bytes(4, 'little'))
        frames = self.req(0xC2, bytes([0x02, 0x0A, 0x00]))
        self.assertEqual([f.cmd for f in frames], [0xC3, 0xC4])
        self.assertEqual(frames[0].payload, bytes([0x02, 0x0A, 0x00]))

    def test_internal_switch_replies_only_without_action(self):
        eng = BaikuSimulatorEngine(build_profile('bms', 'v3', link='internal'),
                                   VirtualDeviceState())
        eng.device.auto_tick_enabled = False
        eng.profile.emulate_quirks = True
        open_raw = BaikuFrame(0x10, 0x01, 0, bytes([0x00, 0x01])).encode()
        frames = [_parse(b) for b in eng.process_incoming_bytes(open_raw)]
        self.assertEqual(len(frames), 1)                 # 已 WORK，无动作 → 回
        self.assertEqual(frames[0].payload, bytes([0x00, 6]))
        close_raw = BaikuFrame(0x10, 0x01, 0, bytes([0x00, 0x00])).encode()
        self.assertEqual(eng.process_incoming_bytes(close_raw), [])  # 有动作 → 不回


if __name__ == '__main__':
    unittest.main()
