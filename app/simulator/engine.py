# -*- coding: utf-8 -*-
"""
engine.py - 百酷仿真通信调度引擎 (严格对应 V2.0 报文规格)
"""

import time
import struct
import threading
from typing import Callable, Optional, Dict, Any

from ..protocol.codec import BaikuFrame, BaikuStreamDecoder, ADDR_MASTER, ADDR_HOST
from ..protocol.models import (
    CMD_CTRL_SWITCH_REQ, CMD_CTRL_SWITCH_ACK,
    CMD_GET_OVERVIEW_REQ, CMD_GET_OVERVIEW_ACK,
    CMD_GET_BMS_REQ, CMD_GET_BMS_ACK,
    CMD_GET_DCAC_REQ, CMD_GET_DCAC_ACK,
    CMD_GET_MPPT_REQ, CMD_GET_MPPT_ACK,
    CMD_GET_USB_REQ, CMD_GET_USB_ACK,
    CMD_GET_DC_REQ, CMD_GET_DC_ACK,
    CMD_GET_SYS_REQ, CMD_GET_SYS_ACK,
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
    DEV_STATE_WORK, DEV_STATE_OTA,
    pack_overview_payload, pack_bms_payload, pack_dcac_payload,
    pack_mppt_payload, pack_usb_payload, pack_dc_payload,
    pack_system_payload, pack_switch_ack, pack_set_pwr_ack,
    pack_cali_ack, pack_mem_ack, pack_write_mem_ack,
    pack_set_print_ack, pack_get_print_ack, pack_sys_set_ack,
    pack_ota_proto_ack, pack_ota_flow_ack
)
from .device import VirtualDeviceState

CMD_NAME_MAP = {
    CMD_CTRL_SWITCH_REQ: "0x01 开关控制下发",
    CMD_CTRL_SWITCH_ACK: "0x02 开关执行应答",
    CMD_GET_OVERVIEW_REQ: "0x07 获取运行概览",
    CMD_GET_OVERVIEW_ACK: "0x08 运行概览应答",
    CMD_GET_BMS_REQ: "0x09 获取BMS参数",
    CMD_GET_BMS_ACK: "0x0A BMS参数应答",
    CMD_GET_DCAC_REQ: "0x0B 获取DCAC参数",
    CMD_GET_DCAC_ACK: "0x0C DCAC参数应答",
    CMD_GET_MPPT_REQ: "0x0D 获取MPPT参数",
    CMD_GET_MPPT_ACK: "0x0E MPPT参数应答",
    CMD_GET_USB_REQ: "0x0F 获取USB参数",
    CMD_GET_USB_ACK: "0x10 USB参数应答",
    CMD_GET_DC_REQ: "0x11 获取DC 12V参数",
    CMD_GET_DC_ACK: "0x12 DC 12V参数应答",
    CMD_GET_SYS_REQ: "0x13 获取系统详细参数",
    CMD_GET_SYS_ACK: "0x14 系统详细参数应答",
    CMD_SET_CHG_PWR_REQ: "0x40 设置充电功率",
    CMD_SET_CHG_PWR_ACK: "0x41 设置充电功率应答",
    CMD_SET_CALI_REQ: "0x44 电流校准触发",
    CMD_SET_CALI_ACK: "0x45 电流校准应答",
    CMD_GET_MEM_REQ: "0x80 读取记忆参数(版本)",
    CMD_GET_MEM_ACK: "0x81 读取记忆参数应答",
    CMD_WRITE_MEM_REQ: "0x82 写入记忆参数",
    CMD_WRITE_MEM_ACK: "0x83 写入记忆参数应答",
    CMD_SET_PRINT_REQ: "0x84 设置打印掩码",
    CMD_SET_PRINT_ACK: "0x85 设置打印掩码应答",
    CMD_GET_PRINT_REQ: "0x86 获取打印掩码",
    CMD_GET_PRINT_ACK: "0x87 获取打印掩码应答",
    CMD_SYS_SET_REQ: "0x88 系统设置/OTA触发",
    CMD_SYS_SET_ACK: "0x89 系统设置应答",
    CMD_SET_OTA_PROTO_REQ: "0xC2 设置升级协议",
    CMD_SET_OTA_PROTO_ACK: "0xC3 设置协议应答",
    CMD_OTA_NAK_START: "0xC4 请求重发/开始",
    CMD_OTA_DATA: "0xC5 下发固件包",
    CMD_OTA_ACK_NEXT: "0xC6 请求下一包ACK",
    CMD_OTA_EOT: "0xC7 固件发送完成",
    CMD_OTA_CANCEL: "0xC8 固件升级取消",
}

class BaikuSimulatorEngine:
    def __init__(self, device: Optional[VirtualDeviceState] = None):
        self.device = device or VirtualDeviceState()
        self.decoder = BaikuStreamDecoder(target_addr=ADDR_MASTER)
        
        # 回调: log_callback(direction, raw_hex, cmd_name, summary)
        self.log_callback: Optional[Callable[[str, str, str, str], None]] = None
        self.cmd_stats: Dict[int, int] = {}
        self.lock = threading.Lock()

    def process_incoming_bytes(self, data: bytes) -> list[bytes]:
        frames = self.decoder.feed(data)
        out_raw_packets = []

        for req_frame in frames:
            with self.lock:
                self.cmd_stats[req_frame.cmd] = self.cmd_stats.get(req_frame.cmd, 0) + 1

            raw_rx_hex = req_frame.encode().hex(' ').upper()
            cmd_name = CMD_NAME_MAP.get(req_frame.cmd, f"0x{req_frame.cmd:02X} 未知指令")

            self.device.tick()

            resp_frame = self._handle_frame(req_frame)
            if resp_frame:
                resp_bytes = resp_frame.encode()
                out_raw_packets.append(resp_bytes)

                raw_tx_hex = resp_bytes.hex(' ').upper()
                resp_name = CMD_NAME_MAP.get(resp_frame.cmd, f"0x{resp_frame.cmd:02X} 应答")

                if self.log_callback:
                    summary_rx = self._summarize_req(req_frame)
                    summary_tx = self._summarize_resp(resp_frame)
                    self.log_callback("RX", raw_rx_hex, cmd_name, summary_rx)
                    self.log_callback("TX", raw_tx_hex, resp_name, summary_tx)
            else:
                if self.log_callback:
                    self.log_callback("RX", raw_rx_hex, cmd_name, "单向指令")

        return out_raw_packets

    def _handle_frame(self, req: BaikuFrame) -> Optional[BaikuFrame]:
        cmd = req.cmd
        p = req.payload
        sn = req.sn

        # 1. 运行概览 (0x07 -> 0x08, 14B)
        if cmd == CMD_GET_OVERVIEW_REQ:
            payload = pack_overview_payload(
                sys_state=self.device.sys_state,
                bat_volt=self.device.bat_volt,
                bat_curr=self.device.bat_curr,
                chg_perm=self.device.chg_perm,
                dsg_perm=self.device.dsg_perm,
                usb_state=self.device.usb_state,
                led_state=self.device.led_state,
                dcac_dis_state=self.device.dcac_dischg_state,
                dc_state=self.device.dc_state,
                dcac_chg_state=self.device.dcac_chg_state,
                mppt_state=self.device.mppt_state,
                soc=self.device.soc
            )
            return BaikuFrame(addr=ADDR_HOST, cmd=CMD_GET_OVERVIEW_ACK, sn=sn, payload=payload)

        # 2. 开关控制 (0x01 -> 0x02, 2B)
        elif cmd == CMD_CTRL_SWITCH_REQ:
            obj = p[0] if len(p) >= 1 else 0
            act = p[1] if len(p) >= 2 else 0
            res_state = self.device.handle_switch_command(obj, act)
            return BaikuFrame(addr=ADDR_HOST, cmd=CMD_CTRL_SWITCH_ACK, sn=sn, payload=pack_switch_ack(obj, res_state))

        # 3. BMS 详情 (0x09 -> 0x0A, 65B)
        elif cmd == CMD_GET_BMS_REQ:
            payload = pack_bms_payload(
                dev_state=self.device.sys_state,
                err_code_u64=0,
                work_state=2 if self.device.bat_curr > 0 else (1 if self.device.bat_curr < 0 else 0),
                perm=self.device.chg_perm | (self.device.dsg_perm << 1),
                auto_off_cnt=1800,
                auto_off_time=3600,
                max_temp=self.device.bat_temp_max,
                min_temp=self.device.bat_temp_min,
                total_soc=self.device.soc,
                total_curr=self.device.bat_curr,
                chg_full_min=self.device.chg_full_min,
                dsg_empty_min=self.device.dsg_empty_min,
                max_chg_pwr=self.device.mppt_chg_pwr_set,
                max_dsg_pwr=2200,
                online_num=1,
                master_num=1,
                state_u16=0x0600,
                host_soc=self.device.soc,
                host_volt=self.device.bat_volt,
                host_curr=self.device.bat_curr,
                host_calc_cap=1000,
                cycle_cnt=self.device.cycle_cnt,
                host_tmax=self.device.bat_temp_max,
                host_tmin=self.device.bat_temp_min,
                board_tmax=self.device.sys_temp_board,
                host_err_u32=0
            )
            return BaikuFrame(addr=ADDR_HOST, cmd=CMD_GET_BMS_ACK, sn=sn, payload=payload)

        # 4. DCAC 逆变详情 (0x0B -> 0x0C, 67B)
        elif cmd == CMD_GET_DCAC_REQ:
            payload = pack_dcac_payload(
                dev_state=self.device.dcac_dischg_state,
                err_code_u32=0,
                chg_state=self.device.dcac_chg_state,
                dischg_state=self.device.dcac_dischg_state,
                para_state=0,
                perm=1,
                auto_off_cnt=0,
                auto_off_time=0,
                max_temp=35,
                in_volt=self.device.ac_in_volt,
                in_curr=self.device.ac_in_curr,
                in_pwr=self.device.ac_in_pwr,
                in_chg_pwr=self.device.ac_in_pwr,
                in_freq=self.device.ac_in_freq,
                out_volt=self.device.ac_out_volt,
                out_curr=self.device.ac_out_curr,
                out_pwr=self.device.ac_out_pwr,
                out_freq=self.device.ac_out_freq,
                para_in_max_pwr=2000,
                para_in_pwr=0,
                para_in_mode=0,
                chg_pwr=self.device.dcac_chg_pwr_set,
                max_in_pwr=2000,
                temp_max=35,
                temp_min=25,
                u_state=0x0100,
                err_dc=0,
                err_ac=0,
                err_grid=0,
                err_sys=0
            )
            return BaikuFrame(addr=ADDR_HOST, cmd=CMD_GET_DCAC_ACK, sn=sn, payload=payload)

        # 5. MPPT 光伏详情 (0x0D -> 0x0E, 44B)
        elif cmd == CMD_GET_MPPT_REQ:
            payload = pack_mppt_payload(
                dev_state=self.device.mppt_state,
                work_mode=1,
                err_code_u32=0,
                auto_off_time=0,
                auto_off_cnt=0,
                in_pwr=self.device.mppt_chg_pwr_set,
                chg_perm=self.device.chg_perm,
                max_temp=38,
                in_type=2,
                rec_err=0,
                in_volt=self.device.pv_volt,
                in_curr=self.device.pv_curr,
                in_pwr_rx=self.device.pv_pwr,
                out_volt=self.device.bat_volt,
                out_curr=int(self.device.pv_pwr / (self.device.bat_volt or 1)),
                out_pwr_rx=self.device.pv_pwr,
                max_in_pwr=10000,
                rec_max_temp=33
            )
            return BaikuFrame(addr=ADDR_HOST, cmd=CMD_GET_MPPT_ACK, sn=sn, payload=payload)

        # 6. USB 详情 (0x0F -> 0x10, 18B)
        elif cmd == CMD_GET_USB_REQ:
            payload = pack_usb_payload(
                dev_state=self.device.usb_state,
                err_bit=self.device.usb_err_bit,
                auto_off_time=0,
                auto_off_cnt=0,
                in_volt=self.device.usb_in_volt,
                in_curr=self.device.usb_in_curr,
                out_pwr=self.device.usb_total_pwr,
                wc_pwr=self.device.usb_wireless_pwr,
                pd_pwr=self.device.usb_typec_pwr,
                max_temp=self.device.usb_temp
            )
            return BaikuFrame(addr=ADDR_HOST, cmd=CMD_GET_USB_ACK, sn=sn, payload=payload)

        # 7. DC 12V 详情 (0x11 -> 0x12, 18B)
        elif cmd == CMD_GET_DC_REQ:
            payload = pack_dc_payload(
                dev_state=self.device.dc_state,
                err_bit=self.device.dc_err_bit,
                in_volt=self.device.dc_in_volt,
                in_curr=self.device.dc_in_curr,
                out_volt=self.device.dc_out_volt,
                out_curr=self.device.dc_out_curr,
                out_pwr=self.device.dc_total_pwr,
                auto_off_time=0,
                auto_off_cnt=0,
                max_temp=self.device.dc_temp
            )
            return BaikuFrame(addr=ADDR_HOST, cmd=CMD_GET_DC_ACK, sn=sn, payload=payload)

        # 8. System 详情 (0x13 -> 0x14, 41B)
        elif cmd == CMD_GET_SYS_REQ:
            payload = pack_system_payload(
                dev_state=self.device.sys_state,
                err_code=self.device.sys_err_code,
                perm=1,
                init_flag=0x003F,
                power_type=1,
                mppt_set_pwr=self.device.mppt_chg_pwr_set,
                dcac_set_pwr=self.device.dcac_chg_pwr_set,
                auto_off_cnt=1800,
                auto_off_time=3600,
                sleep_cnt=0,
                max_temp=self.device.sys_temp_max,
                min_temp=self.device.sys_temp_min,
                board_temp=self.device.sys_temp_board,
                volt_max=self.device.sys_bus_volt_max * 10,
                volt_min=self.device.sys_bus_volt_min * 10,
                out_pwr=self.device.ac_out_pwr + self.device.usb_total_pwr + self.device.dc_total_pwr,
                in_pwr=int(self.device.pv_pwr / 10) + self.device.ac_in_pwr
            )
            return BaikuFrame(addr=ADDR_HOST, cmd=CMD_GET_SYS_ACK, sn=sn, payload=payload)

        # 9. 设置充电功率 (0x40 -> 0x41, 3B)
        elif cmd == CMD_SET_CHG_PWR_REQ:
            obj = p[0] if len(p) >= 1 else 0
            pwr = struct.unpack('<H', p[1:3])[0] if len(p) >= 3 else 0
            self.device.set_charging_power(obj, pwr)
            return BaikuFrame(addr=ADDR_HOST, cmd=CMD_SET_CHG_PWR_ACK, sn=sn, payload=pack_set_pwr_ack(obj, pwr))

        # 10. 电流校准 (0x44 -> 0x45, 2B)
        elif cmd == CMD_SET_CALI_REQ:
            return BaikuFrame(addr=ADDR_HOST, cmd=CMD_SET_CALI_ACK, sn=sn, payload=pack_cali_ack(2))

        # 11. 读取版本/记忆参数 (0x80 -> 0x81, 严格对齐协议 4.11 节与固件解析)
        elif cmd == CMD_GET_MEM_REQ:
            mo = p[0] if len(p) >= 1 else 1
            cat = p[1] if len(p) >= 2 else 0
            sub = p[2] if len(p) >= 3 else 1
            if mo == 1:
                ver_str = f"{self.device.main_sw_ver}\r\n{self.device.main_hw_ver}\r\n"
            else:
                ver_str = f"{self.device.bms_sw_ver}\r\n{self.device.bms_hw_ver}\r\n"
            return BaikuFrame(addr=ADDR_HOST, cmd=CMD_GET_MEM_ACK, sn=sn, payload=pack_mem_ack(mo, ver_str, cat, sub))

        # 12. 写入记忆参数 (0x82 -> 0x83, 1B结果 0=成功)
        elif cmd == CMD_WRITE_MEM_REQ:
            if len(p) > 0:
                copy_len = min(len(p), len(self.device.mem_params))
                self.device.mem_params[:copy_len] = p[:copy_len]
            return BaikuFrame(addr=ADDR_HOST, cmd=CMD_WRITE_MEM_ACK, sn=sn, payload=pack_write_mem_ack(0))

        # 13. 设置调试打印掩码 (0x84 -> 0x85, 1B结果 0=成功)
        elif cmd == CMD_SET_PRINT_REQ:
            if len(p) >= 5:
                self.device.print_log_mask = struct.unpack('<I', p[1:5])[0]
            return BaikuFrame(addr=ADDR_HOST, cmd=CMD_SET_PRINT_ACK, sn=sn, payload=pack_set_print_ack(0))

        # 14. 获取调试打印掩码 (0x86 -> 0x87, 5B: 1B区域 + 4B掩码)
        elif cmd == CMD_GET_PRINT_REQ:
            area = p[0] if len(p) >= 1 else 0
            return BaikuFrame(addr=ADDR_HOST, cmd=CMD_GET_PRINT_ACK, sn=sn, payload=pack_get_print_ack(area, self.device.print_log_mask))

        # 15. 系统设置/OTA触发 (0x88 -> 0x89, 严格按协议 4.15 节: 1B结果 0=成功)
        elif cmd == CMD_SYS_SET_REQ:
            obj = p[0] if len(p) >= 1 else 0
            cmd_val = struct.unpack('<I', p[1:5])[0] if len(p) >= 5 else 0
            if cmd_val == 0xAAAAAAAA:
                self.device.ota_active = True
                self.device.ota_target_obj = obj
                self.device.sys_state = DEV_STATE_OTA
            return BaikuFrame(addr=ADDR_HOST, cmd=CMD_SYS_SET_ACK, sn=sn, payload=pack_sys_set_ack(0))

        # 16. 设置升级协议与总包数协商 (0xC2 -> 0xC3)
        elif cmd == CMD_SET_OTA_PROTO_REQ:
            proto_type = p[0] if len(p) >= 1 else 0x02
            total_packs = struct.unpack('<H', p[1:3])[0] if len(p) >= 3 else 0
            self.device.ota_total_packs = total_packs
            self.device.ota_received_packs = 0
            self.device.ota_received_bytes = 0
            self.device.ota_active = True
            return BaikuFrame(addr=ADDR_HOST, cmd=CMD_SET_OTA_PROTO_ACK, sn=sn, payload=pack_ota_proto_ack(proto_type, total_packs))

        # 17. 固件数据分片推送 (0xC5 -> 0xC6 请求下一包 ACK)
        elif cmd == CMD_OTA_DATA:
            self.device.ota_received_packs += 1
            self.device.ota_received_bytes += len(p)
            return BaikuFrame(addr=ADDR_HOST, cmd=CMD_OTA_ACK_NEXT, sn=sn, payload=pack_ota_flow_ack())

        # 18. 固件传输结束 (0xC7 -> ACK)
        elif cmd == CMD_OTA_EOT:
            self.device.ota_active = False
            self.device.sys_state = DEV_STATE_WORK
            return BaikuFrame(addr=ADDR_HOST, cmd=CMD_OTA_ACK_NEXT, sn=sn, payload=pack_ota_flow_ack())

        # 19. 取消升级中止传输 (0xC8)
        elif cmd == CMD_OTA_CANCEL:
            self.device.ota_active = False
            self.device.sys_state = DEV_STATE_WORK
            return BaikuFrame(addr=ADDR_HOST, cmd=CMD_OTA_CANCEL, sn=sn, payload=pack_ota_flow_ack())

        return None

    def _summarize_req(self, frame: BaikuFrame) -> str:
        cmd = frame.cmd
        p = frame.payload
        if cmd == CMD_GET_OVERVIEW_REQ:
            return "请求主机运行概览 (Page 1/18)"
        elif cmd == CMD_CTRL_SWITCH_REQ:
            obj_names = ["系统总开关", "USB模块", "LED照明", "DCAC放电", "DC 12V", "DCAC充电"]
            obj = p[0] if len(p) >= 1 else 0
            act = p[1] if len(p) >= 2 else 0
            name = obj_names[obj] if obj < len(obj_names) else f"对象{obj}"
            act_str = "翻转" if act == 0xFF else ("开启" if act == 1 else "关闭")
            return f"控制 [{name}] -> {act_str}"
        elif cmd == CMD_SET_CHG_PWR_REQ:
            obj = p[0] if len(p) >= 1 else 0
            pwr = struct.unpack('<H', p[1:3])[0] if len(p) >= 3 else 0
            target = "MPPT" if obj == 0 else "DCAC"
            return f"设定 [{target}] 最大充电功率: {pwr} W"
        elif cmd == CMD_SET_CALI_REQ:
            return "触发主回路电流零点校准 (Page 19)"
        elif cmd == CMD_GET_MEM_REQ:
            mo = p[0] if len(p) >= 1 else 1
            return f"读取模块 {mo} (1=主控/2=BMS) 软硬件版本号 (Page 17)"
        elif cmd == CMD_WRITE_MEM_REQ:
            return f"写入记忆参数: {len(p)} 字节"
        elif cmd == CMD_SET_PRINT_REQ:
            mask = struct.unpack('<I', p[1:5])[0] if len(p) >= 5 else 0
            return f"设置 Print 掩码: 0x{mask:08X}"
        elif cmd == CMD_GET_PRINT_REQ:
            return f"读取 Print 调试打印掩码"
        elif cmd == CMD_SYS_SET_REQ:
            obj = p[0] if len(p) >= 1 else 0
            cmd_val = struct.unpack('<I', p[1:5])[0] if len(p) >= 5 else 0
            if cmd_val == 0xAAAAAAAA:
                return f"OTA请求: 触发对象 {obj} 进入升级模式"
            return f"系统设置: 对象 {obj}, 指令 0x{cmd_val:08X}"
        elif cmd == CMD_SET_OTA_PROTO_REQ:
            proto_type = p[0] if len(p) >= 1 else 0x02
            total_packs = struct.unpack('<H', p[1:3])[0] if len(p) >= 3 else 0
            return f"OTA握手: 协议类型 0x{proto_type:02X}, 总包数 {total_packs}"
        elif cmd == CMD_OTA_DATA:
            return f"OTA接收固件包: SN={frame.sn}, 载荷 {len(p)} B"
        elif cmd == CMD_OTA_EOT:
            return "OTA升级固件下发完成 (EOT)"
        elif cmd == CMD_OTA_CANCEL:
            return "OTA升级已取消 (CAN)"
        return f"载荷 {len(p)} 字节"

    def _summarize_resp(self, frame: BaikuFrame) -> str:
        cmd = frame.cmd
        p = frame.payload

        try:
            if cmd == CMD_GET_OVERVIEW_ACK and len(p) >= 14:
                sys_st, v, i, chg, dsg, usb, led, dcac_dis, dc, dcac_chg, mppt, soc = struct.unpack('<BHhBBBBBBBBB', p[:14])
                return (
                    f"总压={v/100:.2f}V | 总流={i/100:+.2f}A | SOC={soc}% | 充/放许可={chg}/{dsg} | "
                    f"状态:[USB:{usb}, 照明:{led}, 逆变放:{dcac_dis}, DC:{dc}, 交流充:{dcac_chg}, 光伏:{mppt}]"
                )

            elif cmd == CMD_GET_BMS_ACK and len(p) >= 55:
                # 解析 BMS 前 55 字节主要字段
                dev_st, err64, work_st, perm, auto_cnt, auto_t, tmax, tmin = struct.unpack('<BQBBHHhh', p[:19])
                (total_soc, total_curr, chg_full_min, dsg_empty_min, max_chg, max_dsg,
                 online_n, master_n, state16, h_soc, h_volt, h_curr, calc_cap, cycle,
                 htmax, htmin, btmax, err32) = struct.unpack('<HhHHHHBBHHHhHHhhhI', p[19:55])
                return (
                    f"总SOC={total_soc}% | 总流={total_curr/100:+.2f}A | 充满/放空={chg_full_min}/{dsg_empty_min}分 | "
                    f"功率限额(充/放)={max_chg}W/{max_dsg}W | 单机={h_volt/100:.2f}V / {h_soc}% / {calc_cap/10:.1f}Ah / 循环{cycle}次 | "
                    f"温度={htmin}~{htmax}℃ (板载{btmax}℃) | 错误码=0x{err32:08X}"
                )

            elif cmd == CMD_GET_DCAC_ACK and len(p) >= 57:
                # 解析 DCAC 前 57 字节主要字段
                dev_st, err32, chg_st, dis_st, para_st, perm, auto_cnt, auto_t, tmax = struct.unpack('<BIBBBBHHh', p[:15])
                (in_v, in_i, in_p, in_chg_p, in_f, out_v, out_i, out_p, out_f,
                 para_max, para_p, para_m, chg_p, max_in_p, temp_max, temp_min, u_st,
                 err_dc, err_ac, err_grid, err_sys) = struct.unpack('<HHHHHHHHHHHHHhHhhHHHH', p[15:57])
                return (
                    f"AC输入={in_v/10:.1f}V/{in_i/10:.1f}A/{in_p}W/{in_f/10:.1f}Hz | "
                    f"AC输出={out_v/10:.1f}V/{out_i/10:.1f}A/{out_p}W/{out_f/10:.1f}Hz | "
                    f"当前充电={chg_p}W | 最高温={temp_max}℃ | 工作状态=0x{u_st:04X}"
                )

            elif cmd == CMD_GET_MPPT_REQ or (cmd == CMD_GET_MPPT_ACK and len(p) >= 34):
                dev_st, work_m, err32, auto_t, auto_cnt, in_p, chg_perm, tmax = struct.unpack('<BBIHHHBh', p[:15])
                in_type, rec_err, in_v, in_i, in_p_rx, out_v, out_i, out_p_rx, max_in_p, rec_tmax = struct.unpack('<BHHHHHHHHh', p[15:34])
                return (
                    f"PV输入={in_v/10:.1f}V/{in_i/100:.2f}A/{in_p_rx/10:.1f}W | "
                    f"电池输出={out_v/10:.1f}V/{out_i/100:.2f}A/{out_p_rx/10:.1f}W | "
                    f"工作模式={work_m}(PV) | 最高温={tmax}℃"
                )

            elif cmd == CMD_GET_USB_ACK and len(p) >= 18:
                dev_st, err, auto_t, auto_cnt, in_v, in_i, out_p, wc_p, pd_p, tmax = struct.unpack('<BBHHHHHHHh', p[:18])
                return f"输出总功率={out_p}W | Type-C/PD={pd_p}W | 无线充={wc_p}W | 输入={in_v/10:.1f}V/{in_i/10:.1f}A | 最高温={tmax}℃"

            elif cmd == CMD_GET_DC_ACK and len(p) >= 18:
                dev_st, err, in_v, in_i, out_v, out_i, out_p, auto_t, auto_cnt, tmax = struct.unpack('<BBHHHHHHHh', p[:18])
                return f"输出={out_v/10:.1f}V/{out_i/10:.1f}A/{out_p}W | 输入={in_v/10:.1f}V/{in_i/10:.1f}A | 最高温={tmax}℃"

            elif cmd == CMD_GET_SYS_ACK and len(p) >= 31:
                (dev_st, err, perm, init, pwr_type, mppt_set, dcac_set, auto_cnt, auto_t, sleep_cnt,
                 tmax, tmin, board_t, vmax, vmin, out_p, in_p) = struct.unpack('<BHBHB HHHHH hhh HHHH', p[:31])
                return (
                    f"整机输入={in_p}W | 整机输出={out_p}W | 母线极值={vmin/10:.1f}V~{vmax/10:.1f}V | "
                    f"最高温={tmax}℃ (板载{board_t}℃) | 设定功率(MPPT/DCAC)={mppt_set}W/{dcac_set}W | 系统错误=0x{err:04X}"
                )

            elif cmd == CMD_CTRL_SWITCH_ACK and len(p) >= 2:
                obj_names = ["系统总开关", "USB模块", "LED照明", "DCAC放电", "DC 12V", "DCAC充电"]
                obj = p[0]
                st = p[1]
                name = obj_names[obj] if obj < len(obj_names) else f"对象{obj}"
                res_str = "成功开启" if st == 1 else "成功关闭"
                return f"开关应答: [{name}] -> {res_str}"

            elif cmd == CMD_SET_CHG_PWR_ACK and len(p) >= 3:
                obj = p[0]
                pwr = struct.unpack('<H', p[1:3])[0]
                name = "MPPT" if obj == 0 else "DCAC"
                return f"功率应答: [{name}] 生效充电功率 = {pwr} W"

            elif cmd == CMD_SET_CALI_ACK and len(p) >= 2:
                adc_val = struct.unpack('<H', p[:2])[0]
                return f"电流校准应答: 基准 ADC = {adc_val} (校准成功)"

            elif cmd == CMD_GET_MEM_ACK and len(p) >= 3:
                mo = p[0]
                cat = p[1]
                sub = p[2]
                name = "主控" if mo == 1 else "BMS"
                str_data = p[3:].decode('ascii', errors='ignore').replace('\r\n', ' | ').strip()
                return f"版本应答: [{name}] 大类={cat}, 子项={sub} -> {str_data}"

            elif cmd == CMD_WRITE_MEM_ACK:
                return "记忆参数写入应答: 成功 (0x00)"

            elif cmd == CMD_SET_PRINT_ACK:
                return "Print 掩码配置应答: 成功 (0x00)"

            elif cmd == CMD_GET_PRINT_ACK and len(p) >= 5:
                mask = struct.unpack('<I', p[1:5])[0]
                return f"当前生效 Print 打印掩码: 0x{mask:08X}"

            elif cmd == CMD_SYS_SET_ACK:
                return "系统设置/OTA模式触发应答: 成功 (0x00)"

            elif cmd == CMD_SET_OTA_PROTO_ACK and len(p) >= 3:
                proto_type = p[0]
                total_packs = struct.unpack('<H', p[1:3])[0]
                return f"OTA协议握手确认: 协议 0x{proto_type:02X}, 总包数 {total_packs}"

            elif cmd == CMD_OTA_ACK_NEXT:
                return "OTA当前包校验通过，请求发送下一包 (ACK 0xC6)"

            elif cmd == CMD_OTA_CANCEL:
                return "OTA升级已终止确认 (0xC8)"

        except Exception as e:
            return f"应答解析异常: {e}"

        return f"已应答 ({len(frame.payload)} 字节)"
