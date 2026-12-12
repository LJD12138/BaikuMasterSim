# -*- coding: utf-8 -*-
"""
test_full_link.py - 百酷主控通信协议与仿真器全链路离线自动化测试套件
"""

import os
import sys
import struct
import unittest

# 将上级目录加入 sys.path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

from app.protocol.codec import BaikuFrame, BaikuStreamDecoder, ADDR_MASTER, ADDR_HOST, calc_checksum
from app.protocol.models import (
    CMD_GET_OVERVIEW_REQ, CMD_GET_OVERVIEW_ACK,
    CMD_GET_BMS_REQ, CMD_GET_BMS_ACK,
    CMD_GET_DCAC_REQ, CMD_GET_DCAC_ACK,
    CMD_GET_MPPT_REQ, CMD_GET_MPPT_ACK,
    CMD_GET_USB_REQ, CMD_GET_USB_ACK,
    CMD_GET_DC_REQ, CMD_GET_DC_ACK,
    CMD_GET_SYS_REQ, CMD_GET_SYS_ACK,
    CMD_CTRL_SWITCH_REQ, CMD_CTRL_SWITCH_ACK,
    CMD_SET_CHG_PWR_REQ, CMD_SET_CHG_PWR_ACK,
    CMD_SET_CALI_REQ, CMD_SET_CALI_ACK,
    CMD_GET_MEM_REQ, CMD_GET_MEM_ACK,
    CMD_WRITE_MEM_REQ, CMD_WRITE_MEM_ACK,
    CMD_SET_PRINT_REQ, CMD_SET_PRINT_ACK,
    CMD_GET_PRINT_REQ, CMD_GET_PRINT_ACK,
    CMD_SYS_SET_REQ, CMD_SYS_SET_ACK,
    CMD_SET_OTA_PROTO_REQ, CMD_SET_OTA_PROTO_ACK,
    CMD_OTA_NAK_START, CMD_OTA_DATA, CMD_OTA_ACK_NEXT,
    CMD_OTA_EOT, CMD_OTA_CANCEL,
    DEV_STATE_WORK, DEV_STATE_SHUTDOWN, DEV_STATE_OTA,
    SW_OBJ_SYSTEM, SW_OBJ_USB, SW_ACT_ON, SW_ACT_OFF, SW_ACT_TOGGLE
)
from app.simulator.device import VirtualDeviceState
from app.simulator.engine import BaikuSimulatorEngine

class TestBaikuFullLink(unittest.TestCase):
    def setUp(self):
        self.device = VirtualDeviceState()
        self.engine = BaikuSimulatorEngine(self.device)
        self.host_decoder = BaikuStreamDecoder(target_addr=ADDR_HOST)

    def _send_and_receive(self, cmd: int, payload: bytes = b'', sn: int = 0) -> BaikuFrame:
        """模拟上位机发送一帧请求，并由模拟器处理后返回上位机解析出的应答帧"""
        req_frame = BaikuFrame(addr=ADDR_MASTER, cmd=cmd, sn=sn, payload=payload)
        req_bytes = req_frame.encode()
        
        # 模拟器处理
        resp_bytes_list = self.engine.process_incoming_bytes(req_bytes)
        self.assertTrue(len(resp_bytes_list) > 0, f"命令 0x{cmd:02X} 未收到任何应答帧")

        # 上位机接收并解码
        resp_frames = self.host_decoder.feed(resp_bytes_list[0])
        self.assertEqual(len(resp_frames), 1, f"上位机无法解析模拟器应答 0x{cmd:02X}")
        return resp_frames[0]

    def test_01_crc_and_framing(self):
        """测试基础帧编解码与校验和"""
        frame = BaikuFrame(addr=0x20, cmd=0x07, sn=0, payload=b'')
        raw = frame.encode()
        self.assertEqual(raw[0], 0xAA)
        self.assertEqual(raw[1], 0x20)
        self.assertEqual(raw[2], 3)  # len = CMD(1) + SN(1) + CHK(1)
        self.assertEqual(raw[3], 0x07)
        self.assertEqual(raw[4], 0x00)
        # 校验和: ~(0x07 + 0x00) + 1 = 0xF9
        self.assertEqual(raw[5], 0xF9)

        decoder = BaikuStreamDecoder(target_addr=0x20)
        decoded = decoder.feed(raw)
        self.assertEqual(len(decoded), 1)
        self.assertEqual(decoded[0].cmd, 0x07)

    def test_02_overview_0x07_0x08(self):
        """测试 Page 1 / 18: 获取运行概览 (0x07 -> 0x08, 14B)"""
        resp = self._send_and_receive(CMD_GET_OVERVIEW_REQ)
        self.assertEqual(resp.cmd, CMD_GET_OVERVIEW_ACK)
        self.assertEqual(len(resp.payload), 14, "0x08 运行概览 Payload 长度必须为 14 字节")
        
        # 验证格式: sys_state(B), bat_volt(H), bat_curr(h) ... soc(B)
        sys_state, volt, curr = struct.unpack_from('<BHh', resp.payload, 0)
        soc = resp.payload[13]
        self.assertEqual(soc, self.device.soc)
        self.assertEqual(volt, self.device.bat_volt)

    def test_03_bms_0x09_0x0a(self):
        """测试 Page 10: 获取 BMS 参数 (0x09 -> 0x0A, 65B)"""
        resp = self._send_and_receive(CMD_GET_BMS_REQ)
        self.assertEqual(resp.cmd, CMD_GET_BMS_ACK)
        self.assertEqual(len(resp.payload), 65, "0x0A BMS Payload 长度必须为 65 字节")

    def test_04_dcac_0x0b_0x0c(self):
        """测试 Page 11: 获取 DCAC 逆变参数 (0x0B -> 0x0C, 67B)"""
        resp = self._send_and_receive(CMD_GET_DCAC_REQ)
        self.assertEqual(resp.cmd, CMD_GET_DCAC_ACK)
        self.assertEqual(len(resp.payload), 67, "0x0C DCAC Payload 长度必须为 67 字节")

    def test_05_mppt_0x0d_0x0e(self):
        """测试 Page 12: 获取 MPPT 光伏参数 (0x0D -> 0x0E, 44B)"""
        resp = self._send_and_receive(CMD_GET_MPPT_REQ)
        self.assertEqual(resp.cmd, CMD_GET_MPPT_ACK)
        self.assertEqual(len(resp.payload), 44, "0x0E MPPT Payload 长度必须为 44 字节")

    def test_06_usb_0x0f_0x10(self):
        """测试 Page 13: 获取 USB 参数 (0x0F -> 0x10, 18B)"""
        resp = self._send_and_receive(CMD_GET_USB_REQ)
        self.assertEqual(resp.cmd, CMD_GET_USB_ACK)
        self.assertEqual(len(resp.payload), 18, "0x10 USB Payload 长度必须为 18 字节")

    def test_07_dc_0x11_0x12(self):
        """测试 Page 14: 获取 DC 12V 参数 (0x11 -> 0x12, 18B)"""
        resp = self._send_and_receive(CMD_GET_DC_REQ)
        self.assertEqual(resp.cmd, CMD_GET_DC_ACK)
        self.assertEqual(len(resp.payload), 18, "0x12 DC 12V Payload 长度必须为 18 字节")

    def test_08_system_0x13_0x14(self):
        """测试 Page 15: 获取 System 系统详细参数 (0x13 -> 0x14, 41B)"""
        resp = self._send_and_receive(CMD_GET_SYS_REQ)
        self.assertEqual(resp.cmd, CMD_GET_SYS_ACK)
        self.assertEqual(len(resp.payload), 41, "0x14 System Payload 长度必须为 41 字节")

    def test_09_switch_control_0x01_0x02(self):
        """测试 Page 16: 开关控制下发与状态联动 (0x01 -> 0x02)"""
        # 1. 关闭 USB 模块 (obj=1, act=0)
        resp = self._send_and_receive(CMD_CTRL_SWITCH_REQ, bytes([SW_OBJ_USB, SW_ACT_OFF]))
        self.assertEqual(resp.cmd, CMD_CTRL_SWITCH_ACK)
        self.assertEqual(resp.payload, bytes([SW_OBJ_USB, 0]))
        self.assertEqual(self.device.usb_state, DEV_STATE_SHUTDOWN)

        # 2. 翻转 USB 模块 (obj=1, act=0xFF -> 开启)
        resp = self._send_and_receive(CMD_CTRL_SWITCH_REQ, bytes([SW_OBJ_USB, SW_ACT_TOGGLE]))
        self.assertEqual(resp.payload, bytes([SW_OBJ_USB, 1]))
        self.assertEqual(self.device.usb_state, DEV_STATE_WORK)

    def test_10_set_charging_power_0x40_0x41(self):
        """测试 Page 17: 一键充电功率设定 (0x40 -> 0x41)"""
        # 设定 MPPT 为 1000W
        req_p = bytes([0]) + struct.pack('<H', 1000)
        resp = self._send_and_receive(CMD_SET_CHG_PWR_REQ, req_p)
        self.assertEqual(resp.cmd, CMD_SET_CHG_PWR_ACK)
        self.assertEqual(self.device.mppt_chg_pwr_set, 1000)

        # 设定 DCAC 为 1500W
        req_p = bytes([1]) + struct.pack('<H', 1500)
        resp = self._send_and_receive(CMD_SET_CHG_PWR_REQ, req_p)
        self.assertEqual(self.device.dcac_chg_pwr_set, 1500)

    def test_11_calibration_0x44_0x45(self):
        """测试 Page 19: 电流零点校准 (0x44 -> 0x45)"""
        resp = self._send_and_receive(CMD_SET_CALI_REQ, bytes([0, 0]))
        self.assertEqual(resp.cmd, CMD_SET_CALI_ACK)
        res = struct.unpack('<H', resp.payload)[0]
        self.assertEqual(res, 2, "校准结果必须应答 2 (成功)")

    def test_12_read_version_0x80_0x81(self):
        """测试 Page 17: 读取主控与 BMS 版本号 (0x80 -> 0x81, 对齐 MO+大类+子项+字符串)"""
        # 读取主控 (mo=1, cat=0, sub=1)
        resp = self._send_and_receive(CMD_GET_MEM_REQ, bytes([1, 0, 1]))
        self.assertEqual(resp.cmd, CMD_GET_MEM_ACK)
        self.assertEqual(resp.payload[0], 1, "MO必须为1")
        self.assertEqual(resp.payload[1], 0, "大类必须为0")
        self.assertEqual(resp.payload[2], 1, "子项必须为1")
        ver_text = resp.payload[3:].decode('ascii', errors='ignore')
        self.assertIn("V2.1.0", ver_text)
        self.assertIn("HW_1.0", ver_text)

    def test_13_ota_trigger_0x88_0x89(self):
        """测试 Page 20: OTA 升级触发指令 (0x88 -> 0x89)"""
        # 触发主控升级 (obj=1, magic=0xAAAAAAAA)
        req_p = bytes([1]) + struct.pack('<I', 0xAAAAAAAA)
        resp = self._send_and_receive(CMD_SYS_SET_REQ, req_p)
        self.assertEqual(resp.cmd, CMD_SYS_SET_ACK)
        self.assertEqual(len(resp.payload), 1, "0x89 应答载荷按协议 4.15 节为 1 字节")
        self.assertEqual(resp.payload[0], 0, "执行结果必须为 0 (成功)")
        self.assertTrue(self.device.ota_active)
        self.assertEqual(self.device.sys_state, DEV_STATE_OTA)

    def test_14_write_mem_0x82_0x83(self):
        """测试 4.12: 写入记忆参数 (0x82 -> 0x83)"""
        data = bytes([0x12, 0x34, 0x56, 0x78])
        resp = self._send_and_receive(CMD_WRITE_MEM_REQ, data)
        self.assertEqual(resp.cmd, CMD_WRITE_MEM_ACK)
        self.assertEqual(resp.payload, bytes([0]))
        self.assertEqual(self.device.mem_params[:4], data)

    def test_15_print_mask_0x84_0x87(self):
        """测试 4.13/4.14: 设置与读取 Print 调试打印掩码 (0x84/0x85, 0x86/0x87)"""
        # 1. 设置掩码
        mask_val = 0x00010041
        req_set = bytes([0]) + struct.pack('<I', mask_val)
        resp_set = self._send_and_receive(CMD_SET_PRINT_REQ, req_set)
        self.assertEqual(resp_set.cmd, CMD_SET_PRINT_ACK)
        self.assertEqual(resp_set.payload, bytes([0]))
        self.assertEqual(self.device.print_log_mask, mask_val)

        # 2. 读取掩码
        resp_get = self._send_and_receive(CMD_GET_PRINT_REQ, bytes([0]))
        self.assertEqual(resp_get.cmd, CMD_GET_PRINT_ACK)
        self.assertEqual(len(resp_get.payload), 5)
        self.assertEqual(resp_get.payload[0], 0)
        ret_mask = struct.unpack('<I', resp_get.payload[1:5])[0]
        self.assertEqual(ret_mask, mask_val)

    def test_16_ota_firmware_flow(self):
        """测试 4.16: 固件升级完整流控链路 (0xC2/C3 -> 0xC5/C6 -> 0xC7)"""
        # 1. 协商协议与总包数 (3包)
        req_proto = bytes([0x02]) + struct.pack('<H', 3)
        resp_proto = self._send_and_receive(CMD_SET_OTA_PROTO_REQ, req_proto)
        self.assertEqual(resp_proto.cmd, CMD_SET_OTA_PROTO_ACK)
        self.assertEqual(resp_proto.payload, req_proto)
        self.assertEqual(self.device.ota_total_packs, 3)

        # 2. 依次推送 3 个固件数据包 (SN 0, 1, 2)
        for sn in range(3):
            data_pkt = bytes([0xAA] * 64)
            resp_ack = self._send_and_receive(CMD_OTA_DATA, data_pkt, sn=sn)
            self.assertEqual(resp_ack.cmd, CMD_OTA_ACK_NEXT, f"第 {sn} 包应回复 ACK 0xC6")
        
        self.assertEqual(self.device.ota_received_packs, 3)
        self.assertEqual(self.device.ota_received_bytes, 192)

        # 3. 发送完成 EOT (0xC7)
        resp_eot = self._send_and_receive(CMD_OTA_EOT)
        self.assertEqual(resp_eot.cmd, CMD_OTA_ACK_NEXT)
        self.assertFalse(self.device.ota_active)
        self.assertEqual(self.device.sys_state, DEV_STATE_WORK)

    def test_17_fault_injection(self):
        """测试故障注入仿真与状态报文联动"""
        # 1. 注入整机过温故障
        self.device.inject_fault('sys_ot', enable=True)
        resp_sys = self._send_and_receive(CMD_GET_SYS_REQ)
        self.assertEqual(resp_sys.cmd, CMD_GET_SYS_ACK)
        # err_code 在偏移 1~2
        err_code = struct.unpack('<H', resp_sys.payload[1:3])[0]
        self.assertTrue(err_code & 0x0001 != 0, "系统错误字 bit0 (过温) 必须置位")
        # max_temp 在偏移 17~18
        max_temp = struct.unpack('<h', resp_sys.payload[17:19])[0]
        self.assertEqual(max_temp, 68)

        # 2. 清除所有故障
        self.device.inject_fault('clear_all')
        resp_clean = self._send_and_receive(CMD_GET_SYS_REQ)
        err_clean = struct.unpack('<H', resp_clean.payload[1:3])[0]
        self.assertEqual(err_clean, 0, "故障清除后错误字必须清零")

    def test_18_scenarios_and_current_calculation(self):
        """测试典型工况与电池电流计算 (严格验证 -2937 与 -35 对应关系)"""
        # 1. 1500W大放电工况 -> 电流必须为 -2937 (即 -29.37A)
        self.device.apply_preset_scenario('discharge_1500w')
        self.assertEqual(self.device.bat_curr, -2937)
        resp = self._send_and_receive(CMD_GET_OVERVIEW_REQ)
        curr = struct.unpack_from('<h', resp.payload, 3)[0]
        self.assertEqual(curr, -2937, "0x08 报文中电池电流必须下发 -2937 (对应 -29.37A)")

        # 2. 微功率抵消工况 -> 电流必须为 -35 (即 -0.35A)
        self.device.apply_preset_scenario('micro_balance')
        self.assertEqual(self.device.bat_curr, -35)
        resp = self._send_and_receive(CMD_GET_OVERVIEW_REQ)
        curr = struct.unpack_from('<h', resp.payload, 3)[0]
        self.assertEqual(curr, -35, "0x08 报文中电池电流必须下发 -35 (对应 -0.35A)")

        # 3. 待机零电流工况 -> 电流为 0
        self.device.apply_preset_scenario('standby_zero')
        self.assertEqual(self.device.bat_curr, 0)
        resp = self._send_and_receive(CMD_GET_OVERVIEW_REQ)
        curr = struct.unpack_from('<h', resp.payload, 3)[0]
        self.assertEqual(curr, 0)

if __name__ == '__main__':
    unittest.main(verbosity=2)
