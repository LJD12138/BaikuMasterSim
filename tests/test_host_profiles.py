# -*- coding: utf-8 -*-
"""Host V2 / V2.1 全指令载荷长度指纹、静默规则、记忆参数与故障透传测试"""

import unittest

from app.protocol.codec import BaikuFrame
from app.protocol.common import DevState
from app.simulator.device import VirtualDeviceState
from app.simulator.engine import BaikuSimulatorEngine
from app.simulator.ota_manager import OTA_BOOT_WAIT_PROTO, OTA_IDLE
from app.simulator.profile import build_profile


def build(version='v2', device=None):
    prof = build_profile('host', version)
    eng = BaikuSimulatorEngine(prof, device or VirtualDeviceState())
    eng.device.auto_tick_enabled = False
    return eng


def req(eng, cmd, payload=b'', sn=0):
    raw = BaikuFrame(0x20, cmd, sn, payload).encode()
    return [_parse(b) for b in eng.process_incoming_bytes(raw)]


def _parse(raw: bytes) -> BaikuFrame:
    from app.protocol.common import calc_checksum
    addr, frame_len = raw[1], raw[2]
    body = raw[3:3 + frame_len - 1]
    assert raw[-1] == calc_checksum(body), 'checksum mismatch'
    return BaikuFrame(addr, body[0], body[1], body[2:])


class TestHostV2Lengths(unittest.TestCase):
    def setUp(self):
        self.eng = build('v2')

    def one(self, cmd, payload=b''):
        frames = req(self.eng, cmd, payload)
        self.assertEqual(len(frames), 1, f'0x{cmd:02X} 应回 1 帧')
        self.assertEqual(frames[0].addr, 0xEF)
        return frames[0]

    def test_overview_14(self):
        self.assertEqual(len(self.one(0x07, b'\x00').payload), 14)

    def test_bms_165_and_65(self):
        self.assertEqual(len(self.one(0x09, b'\x00').payload), 165)
        self.assertEqual(len(self.one(0x09, b'\x01').payload), 65)

    def test_dcac_67(self):
        self.assertEqual(len(self.one(0x0B, b'\x00').payload), 67)

    def test_mppt_44(self):
        self.assertEqual(len(self.one(0x0D, b'\x00').payload), 44)

    def test_usb_15(self):
        self.assertEqual(len(self.one(0x0F, b'\x00').payload), 15)

    def test_dc_18(self):
        self.assertEqual(len(self.one(0x11, b'\x00').payload), 18)

    def test_system_41(self):
        self.assertEqual(len(self.one(0x13, b'\x00').payload), 41)

    def test_system_bus_volt_unit_0v01(self):
        """0x14 最高/最低电压单位为 0.01V，584/432 需 ×10 后下发"""
        p = self.one(0x13, b'\x00').payload
        self.assertEqual(int.from_bytes(p[23:25], 'little'), 5840)
        self.assertEqual(int.from_bytes(p[25:27], 'little'), 4320)

    def test_module_states_n(self):
        self.assertEqual(len(self.one(0x03, bytes([0x00, 0x08])).payload), 8)
        self.assertEqual(len(self.one(0x03, bytes([0x05, 0x03])).payload), 3)

    def test_chg_pwr_3(self):
        f = self.one(0x40, bytes([0x00]) + (1000).to_bytes(2, 'little'))
        self.assertEqual(f.cmd, 0x41)
        self.assertEqual(len(f.payload), 3)
        self.assertEqual(self.eng.device.mppt_chg_pwr_set, 1000)

    def test_cali_3(self):
        f = self.one(0x44, b'\x00')
        self.assertEqual((f.cmd, len(f.payload)), (0x45, 3))

    def test_print_5(self):
        f = self.one(0x86, b'\x00')
        self.assertEqual((f.cmd, len(f.payload)), (0x87, 5))

    def test_sys_set_1(self):
        f = self.one(0x88, bytes([0x01]) + (0x88888888).to_bytes(4, 'little'))
        self.assertEqual((f.cmd, f.payload), (0x89, b'\x00'))

    def test_mppt_out_volt_unit_is_0v1(self):
        """0x0E 输出电压单位 0.1V，不得把 0.01V 的 bat_volt 直接填入"""
        p = self.one(0x0D, b'\x00').payload
        out_volt = int.from_bytes(p[24:26], 'little')
        self.assertEqual(out_volt, self.eng.device.bat_volt // 10)

    def test_system_power_offsets(self):
        p = self.one(0x13, b'\x00').payload
        out_pwr = int.from_bytes(p[27:29], 'little')
        in_pwr = int.from_bytes(p[29:31], 'little')
        expect_in, expect_out, _ = self.eng.device.get_net_power()
        self.assertEqual((in_pwr, out_pwr), (expect_in, expect_out))

    def test_switch_returns_devstate(self):
        f = self.one(0x01, bytes([0x01, 0x00]))
        self.assertEqual(f.payload[1], 3)             # USB 关闭 -> DevState.SHUT_DOWN
        f = self.one(0x01, bytes([0x03, 0x01]))
        self.assertEqual(f.payload[1], 5)             # 逆变放电 -> InOutState.WORK


class TestHostV2SysSet(unittest.TestCase):
    """0x88 子模块升级联动：子模块对象只改目标状态，不把 Host 自己拉进 BOOT"""

    def setUp(self):
        self.eng = build('v2')

    def sys_set(self, obj, cmd):
        return req(self.eng, 0x88, bytes([obj]) + cmd.to_bytes(4, 'little'))

    def test_host_upgrade_enters_boot(self):
        f = self.sys_set(0x01, 0xAAAAAAAA)[0]
        self.assertEqual((f.cmd, f.payload), (0x89, b'\x00'))
        self.assertEqual(self.eng.device.sys_state, DevState.OTA)
        self.assertEqual(self.eng.ota.state, OTA_BOOT_WAIT_PROTO)

    def test_bms_upgrade_links_bms_only(self):
        f = self.sys_set(0x02, 0xAAAAAAAA)[0]
        self.assertEqual((f.cmd, f.payload), (0x89, b'\x00'))
        self.assertEqual(self.eng.device.bms_state, DevState.OTA)
        self.assertEqual(self.eng.device.sys_state, DevState.WORK)
        self.assertEqual(self.eng.ota.state, OTA_IDLE)
        self.assertEqual(req(self.eng, 0x09, b'\x00')[0].payload[0], DevState.OTA)

    def test_dcac_upgrade_links_dcac_only(self):
        f = self.sys_set(0x04, 0xAAAAAAAA)[0]
        self.assertEqual((f.cmd, f.payload), (0x89, b'\x00'))
        self.assertEqual(self.eng.device.dcac_state, DevState.OTA)
        self.assertEqual(self.eng.device.sys_state, DevState.WORK)
        self.assertEqual(req(self.eng, 0x0B, b'\x00')[0].payload[0], DevState.OTA)

    def test_megmeet_ac_dc_upgrade_links_targets(self):
        self.assertEqual(self.sys_set(0x05, 0xAAAAAAAA)[0].payload, b'\x00')
        self.assertEqual(self.sys_set(0x06, 0xAAAAAAAA)[0].payload, b'\x00')
        self.assertEqual(self.eng.device.megmeet_ac_state, DevState.OTA)
        self.assertEqual(self.eng.device.megmeet_dc_state, DevState.OTA)
        self.assertEqual(self.eng.device.sys_state, DevState.WORK)

    def test_init_finish_restores_module_work(self):
        self.sys_set(0x02, 0xAAAAAAAA)
        f = self.sys_set(0x02, 0x88888888)[0]
        self.assertEqual((f.cmd, f.payload), (0x89, b'\x00'))
        self.assertEqual(self.eng.device.bms_state, DevState.WORK)

    def test_init_finish_restores_host_work(self):
        self.sys_set(0x01, 0xAAAAAAAA)
        self.assertEqual(self.eng.device.sys_state, DevState.OTA)
        f = self.sys_set(0x01, 0x88888888)[0]
        self.assertEqual((f.cmd, f.payload), (0x89, b'\x00'))
        self.assertEqual(self.eng.device.sys_state, DevState.WORK)
        self.assertEqual(self.eng.ota.state, OTA_IDLE)

    def test_unsupported_object_returns_ff(self):
        f = self.sys_set(0x03, 0xAAAAAAAA)[0]
        self.assertEqual((f.cmd, f.payload), (0x89, b'\xFF'))

    def test_bad_length_returns_ff(self):
        f = req(self.eng, 0x88, b'\x01\xAA')[0]
        self.assertEqual((f.cmd, f.payload), (0x89, b'\xFF'))


class TestHostV2Silence(unittest.TestCase):
    def setUp(self):
        self.eng = build('v2')

    def assertSilent(self, cmd, payload=b''):
        self.assertEqual(req(self.eng, cmd, payload), [], f'0x{cmd:02X} 应静默')

    def test_heartbeat_silent(self):
        self.assertSilent(0x00, b'\x00')

    def test_switch_invalid(self):
        self.assertSilent(0x01, b'\x01')
        self.assertSilent(0x01, bytes([0x06, 0x01]))
        self.assertSilent(0x01, bytes([0x01, 0x02]))

    def test_chg_pwr_over_rating(self):
        self.assertSilent(0x40, bytes([0x00]) + (9999).to_bytes(2, 'little'))
        self.assertSilent(0x40, bytes([0x00]))
        self.assertSilent(0x40, bytes([0x05, 0x01, 0x00]))

    def test_cali_rtc_silent(self):
        self.assertSilent(0x44, b'\x01')

    def test_mem_undefined_silent(self):
        self.assertSilent(0x80, bytes([0x01, 0x09, 0x00]))
        self.assertSilent(0x80, bytes([0x03, 0x00, 0x00]))
        self.assertSilent(0x80, bytes([0x01, 0x00]))
        self.assertSilent(0x82, b'\x01\x00')

    def test_module_states_out_of_range(self):
        self.assertSilent(0x03, bytes([0x0A, 0x01]))
        self.assertSilent(0x03, bytes([0x00, 0x09]))


class TestHostV21(unittest.TestCase):
    def setUp(self):
        self.eng = build('v2.1')

    def one(self, cmd, payload=b''):
        frames = req(self.eng, cmd, payload)
        self.assertEqual(len(frames), 1)
        return frames[0]

    def test_bms_always_165(self):
        self.assertEqual(len(self.one(0x09, b'\x01').payload), 165)

    def test_usb_19(self):
        self.assertEqual(len(self.one(0x0F, b'\x00').payload), 19)

    def test_cali_2(self):
        f = self.one(0x44, b'\x00')
        self.assertEqual((f.cmd, len(f.payload)), (0x45, 2))

    def test_switch_binary(self):
        self.assertEqual(self.one(0x01, bytes([0x03, 0x01])).payload[1], 1)
        self.assertEqual(self.one(0x01, bytes([0x03, 0x00])).payload[1], 0)

    def test_deleted_commands(self):
        for cmd, payload in ((0x03, b'\x00\x08'), (0x05, b'\x00' * 7), (0x82, b'\x01\x00\x00' + b'\x00' * 8)):
            self.assertEqual(req(self.eng, cmd, payload), [], f'0x{cmd:02X} 应静默')

    def test_version_string_54(self):
        f = self.one(0x80, bytes([0x01, 0x00, 0x01]))
        self.assertEqual(len(f.payload), 3 + 54)

    def test_sys_other_item_silent(self):
        self.assertEqual(req(self.eng, 0x80, bytes([0x01, 0x00, 0x00])), [])

    def test_sys_set_bms_upgrade_links_state(self):
        f = req(self.eng, 0x88,
                bytes([0x02]) + (0xAAAAAAAA).to_bytes(4, 'little'))[0]
        self.assertEqual((f.cmd, f.payload), (0x89, b'\x00'))
        self.assertEqual(self.eng.device.bms_state, DevState.OTA)
        self.assertEqual(self.eng.device.sys_state, DevState.WORK)


class TestVersionStrings(unittest.TestCase):
    def test_host_versions_are_profile_specific(self):
        expect = {
            'v1': 'G2403_Ver_1',
            'v1.1': 'G2003_V1_Ver_1.1',
            'v2': 'HS803_V2_Ver_2',
            'v2.1': 'G2404_Ver_2.1',
        }
        for ver, want in expect.items():
            eng = build(ver)
            self.assertEqual(eng.device.main_sw_ver, want)
            self.assertEqual(eng.device.main_hw_ver, want.split('_Ver_')[0] + '_HW_1_0')


class TestMemoryParams(unittest.TestCase):
    def setUp(self):
        self.eng = build('v2')

    def test_read_sys_param(self):
        f = req(self.eng, 0x80, bytes([0x01, 0x00, 0x00]))[0]
        self.assertEqual(f.payload[:3], bytes([0x01, 0x00, 0x00]))
        self.assertEqual(len(f.payload), 3 + 8)

    def test_write_then_read(self):
        data = bytes([1, 55, 0xF6]) + (600).to_bytes(2, 'little') + (400).to_bytes(2, 'little') + b'\x01'
        ack = req(self.eng, 0x82, bytes([0x01, 0x00, 0x00]) + data)[0]
        self.assertEqual(ack.payload, b'\x00')
        self.assertEqual(req(self.eng, 0x80, bytes([0x01, 0x00, 0x00]))[0].payload[3:], data)

    def test_write_wrong_len(self):
        ack = req(self.eng, 0x82, bytes([0x01, 0x00, 0x00]) + b'\x00' * 5)[0]
        self.assertEqual(ack.payload, b'\xFF')

    def test_write_readonly(self):
        ack = req(self.eng, 0x82, bytes([0x01, 0x00, 0x02]) + b'\x00' * 108)[0]
        self.assertEqual(ack.payload, b'\xFF')

    def test_write_bms_module_fails(self):
        ack = req(self.eng, 0x82, bytes([0x02, 0x00, 0x00]) + b'\x00' * 8)[0]
        self.assertEqual(ack.payload, b'\xFF')

    def test_bms_module_passthrough(self):
        f = req(self.eng, 0x80, bytes([0x02, 0x00, 0x00]))[0]
        self.assertEqual(f.payload[:3], bytes([0x02, 0x00, 0x00]))
        self.assertEqual(len(f.payload), 3 + 9)

    def test_write_dcac_and_mppt_mem_updates_device_ratings(self):
        # DcacMemParam_T (25B)：偏移 10~11 为 usInPwrRating(W)，偏移 22~23 为 usAcOutFreq(0=50Hz,1=60Hz)
        dcac = bytearray(req(self.eng, 0x80, bytes([0x01, 0x02, 0x00]))[0].payload[3:])
        dcac[10:12] = (1200).to_bytes(2, 'little')
        dcac[22:24] = (1).to_bytes(2, 'little')
        self.assertEqual(req(self.eng, 0x82, bytes([0x01, 0x02, 0x00]) + bytes(dcac))[0].payload, b'\x00')
        self.assertEqual(self.eng.device.dcac_in_pwr_rating, 1200)
        self.assertEqual(self.eng.device.ac_out_freq, 600)
        # 超过新额定功率 1200W 应静默
        self.assertEqual(req(self.eng, 0x40, bytes([0x01]) + (1300).to_bytes(2, 'little')), [])
        self.assertEqual(len(req(self.eng, 0x40, bytes([0x01]) + (1200).to_bytes(2, 'little'))), 1)

        # MpptMemParam_T (11B)：偏移 9~10 为 usInPwrRating(0.1W)
        mppt = bytearray(req(self.eng, 0x80, bytes([0x01, 0x03, 0x00]))[0].payload[3:])
        mppt[9:11] = (9000).to_bytes(2, 'little')       # 900.0W
        self.assertEqual(req(self.eng, 0x82, bytes([0x01, 0x03, 0x00]) + bytes(mppt))[0].payload, b'\x00')
        self.assertEqual(self.eng.device.mppt_in_pwr_rating, 900)
        self.assertEqual(req(self.eng, 0x40, bytes([0x00]) + (950).to_bytes(2, 'little')), [])

    def test_all_declared_items_lengths(self):
        expect = {(0x00, 0x00): 8, (0x00, 0x02): 108, (0x00, 0x03): 112,
                  (0x01, 0x00): 10, (0x02, 0x00): 25, (0x02, 0x01): 8,
                  (0x03, 0x00): 11, (0x04, 0x00): 9, (0x05, 0x00): 4}
        for (obj, item), length in expect.items():
            f = req(self.eng, 0x80, bytes([0x01, obj, item]))
            self.assertEqual(len(f), 1, f'obj={obj} item={item}')
            self.assertEqual(len(f[0].payload), 3 + length, f'obj={obj} item={item}')


class TestFaultPropagation(unittest.TestCase):
    def setUp(self):
        self.eng = build('v2')

    def test_bms_fault_reaches_bms_payload(self):
        self.eng.inject_fault('bms_fault', True)
        p = req(self.eng, 0x09, b'\x00')[0].payload
        err = int.from_bytes(p[1:9], 'little')
        self.assertNotEqual(err, 0)

    def test_dcac_fault_reaches_dcac_payload(self):
        self.eng.inject_fault('dcac_fault', True)
        p = req(self.eng, 0x0B, b'\x00')[0].payload
        self.assertNotEqual(int.from_bytes(p[1:5], 'little'), 0)

    def test_mppt_fault_reaches_mppt_payload(self):
        self.eng.inject_fault('mppt_fault', True)
        p = req(self.eng, 0x0D, b'\x00')[0].payload
        self.assertNotEqual(int.from_bytes(p[2:6], 'little'), 0)

    def test_sys_fault_reaches_system_payload(self):
        self.eng.inject_fault('sys_ot', True)
        p = req(self.eng, 0x13, b'\x00')[0].payload
        self.assertTrue(int.from_bytes(p[1:3], 'little') & 0x01)

    def test_state_t_log_lock_and_discharge_bit(self):
        self.eng.device.log_lock = True
        self.eng.device.dsg_perm = 0
        p = req(self.eng, 0x09, b'\x00')[0].payload
        state_t = int.from_bytes(p[34:36], 'little')
        self.assertTrue(state_t & 0x0002)        # 禁止放电 -> bit1=1
        self.assertTrue(state_t & 0x0004)        # 日志锁


class TestEngineConcurrencyAndLogging(unittest.TestCase):
    def test_async_packets_logged_as_push(self):
        eng = BaikuSimulatorEngine(build_profile('mppt', 'v1'), VirtualDeviceState())
        events = []
        eng.log_callback = lambda d, raw, name, summary: events.append((d, name))
        eng.process_incoming_bytes(BaikuFrame(0xEF, 0x07, 0, b'\x00').encode())
        eng.poll_async_packets(10.0)
        dirs = [d for d, _ in events]
        self.assertIn('RX', dirs)
        self.assertIn('TX', dirs)
        self.assertIn('PUSH', dirs)

    def test_concurrent_profile_switch_and_poll(self):
        import threading
        eng = build('v2')
        errors = []
        profiles = [
            build_profile('host', 'v2'),
            build_profile('bms', 'v3'),
            build_profile('mppt', 'v1'),
        ]

        def switcher():
            try:
                for i in range(60):
                    eng.set_profile(profiles[i % len(profiles)])
            except Exception as exc:
                errors.append(exc)

        def worker():
            try:
                frame = BaikuFrame(0x20, 0x07, 0, b'\x00').encode()
                for i in range(60):
                    eng.process_incoming_bytes(frame)
                    eng.poll_async_packets(100.0 + i * 0.3)
                    eng.snapshot()
            except Exception as exc:
                errors.append(exc)

        t1 = threading.Thread(target=switcher)
        t2 = threading.Thread(target=worker)
        t1.start()
        t2.start()
        t1.join()
        t2.join()
        self.assertEqual(errors, [])


if __name__ == '__main__':
    unittest.main()
