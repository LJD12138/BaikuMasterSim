# -*- coding: utf-8 -*-
"""
legacy_host_codec.py - Host V1 / V1.1 历史版本载荷打包

V1 与 V1.1 的差异集中在单位与字段集（对齐 01_Host分册_V1 / V1.1）：
  V1  : 0x0A 140B、0x0C 64B（电压 1V、温度 0.1℃）、0x0E 35B（无任务块）、
        0x10 14B（电流 mA）、0x12 12B、0x14 42B、0x41 2B、0x45 2B、0x84 4B
  V1.1: 0x0A 57B、0x0C 67B、0x0E 44B（输出固定 0）、0x10 19B、0x12 18B、
        0x14 41B、0x41 3B、0x81 57B、0x83 187B
"""

from __future__ import annotations

import struct

from .common import host_v1_state, i16, pack_char_array, pack_task_debug, u16, u32, u8

# ==============================================================================
# 0x0A BMS
# ==============================================================================


def _pack_devinfo_16(slot) -> bytes:
    """V1 DevInfo_T（16B）"""
    return struct.pack('<HHhHHhhH', u16(slot.soc), u16(slot.volt), i16(slot.curr),
                       u16(slot.cap), u16(0), i16(slot.temp_max), i16(slot.temp_min),
                       u16(slot.err & 0xFFFF))


def pack_bms_v1(d) -> bytes:
    head = struct.pack(
        '<BBIIIhhBB' + 'HhHHHBBH',
        u8(host_v1_state(d.bms_state)), u8(d.work_state), u32(d.bms_host_err_u32), u32(0), u32(0),
        i16(d.bat_temp_max), i16(d.bat_temp_min), u8(d.chg_perm), u8(d.dsg_perm),
        u16(d.soc), i16(d.bat_curr), u16(d.chg_full_min), u16(d.dsg_empty_min),
        u16(d.mppt_chg_pwr_set), u8(d.para_online_num), u8(d.para_online_num),
        u16(d.state_t),
    )
    body = b''.join(_pack_devinfo_16(d.para_slots[i]) for i in range(6))
    return head + body + pack_task_debug(2, 3)


def pack_bms_v11(d) -> bytes:
    slot = d.para_slots[0]
    head = struct.pack(
        '<BIBBHHhhHhHHHBBH',
        u8(d.bms_state), u32(d.bms_host_err_u32), u8(d.work_state), u8(d.perm_byte),
        u16(0), u16(0), i16(d.bat_temp_max), i16(d.bat_temp_min),
        u16(d.soc), i16(d.bat_curr), u16(d.chg_full_min), u16(d.dsg_empty_min),
        u16(0), u8(0), u8(0), u16(d.state_t),
    )
    devinfo = struct.pack('<HHhHHhhhH', u16(slot.soc), u16(slot.volt), i16(slot.curr),
                          u16(slot.cap), u16(0), i16(slot.temp_max), i16(slot.temp_min),
                          i16(slot.temp_max + 3), u16(slot.err & 0xFFFF))
    return head + devinfo + pack_task_debug(2, 3)


# ==============================================================================
# 0x0C DCAC
# ==============================================================================


def pack_dcac_v1(d) -> bytes:
    head = struct.pack(
        '<BBBBIIIhBB',
        u8(host_v1_state(d.dcac_state)), u8(d.dcac_chg_state), u8(d.dcac_dischg_state), u8(0),
        u32(d.dcac_err_u32), u32(0), u32(0), i16(d.dcac_temp_max),
        u8(d.chg_perm), u8(d.dsg_perm),
    )
    in_volt_v = max(1, d.ac_in_volt // 10)
    body = struct.pack(
        '<HHHHHHHHH' + 'hh' + 'HHHH' + 'HH',
        u16(in_volt_v), u16(d.ac_in_pwr * 10 // in_volt_v), u16(d.ac_in_pwr),
        u16(d.ac_in_freq),
        u16(d.ac_out_volt // 10), u16(d.ac_out_curr), u16(d.ac_out_pwr), u16(d.ac_out_freq),
        u16(0),
        i16(d.dcac_temp_min * 10), i16(d.dcac_temp_max * 10),
        u16(d.dcac_rx_errs[0]), u16(d.dcac_rx_errs[1]), u16(d.dcac_rx_errs[2]), u16(0),
        u16(d.dcac_chg_pwr_set), u16(0),
    )
    return head + body + pack_task_debug(2, 5)


def pack_dcac_v11(d) -> bytes:
    head = struct.pack(
        '<BIBBBBHHh',
        u8(d.dcac_state), u32(d.dcac_err_u32), u8(d.dcac_chg_state),
        u8(d.dcac_dischg_state), u8(0), u8(0x03), u16(0), u16(0), i16(d.dcac_temp_max),
    )
    body = struct.pack(
        '<HHHHHHHHHHHHhHhhHHHHH',
        u16(d.ac_in_volt), u16(d.ac_in_curr * 10), u16(d.ac_in_pwr), u16(d.ac_in_pwr),
        u16(d.ac_in_freq),
        u16(d.ac_out_volt), u16(d.ac_out_curr * 10), u16(d.ac_out_pwr), u16(d.ac_out_freq),
        u16(0), u16(0), u16(0),
        i16(d.dcac_chg_pwr_set), u16(0),
        i16(d.dcac_temp_max), i16(d.dcac_temp_min),
        u16(0x0100 if d.dcac_dischg_state == 5 else 0),
        u16(d.dcac_rx_errs[0]), u16(d.dcac_rx_errs[1]),
        u16(d.dcac_rx_errs[2]), u16(d.dcac_rx_errs[3]),
    )
    return head + body + pack_task_debug(2, 5)


# ==============================================================================
# 0x0E MPPT
# ==============================================================================


def pack_mppt_v1(d) -> bytes:
    """35B，电压 0.01V、功率 W、温度 1℃，无任务块"""
    return struct.pack(
        '<BBIIIHBh' + 'HHHHHHhH',
        u8(host_v1_state(d.mppt_state)), u8(d.mppt_work_mode), u32(d.mppt_err_u32), u32(0), u32(0),
        u16(d.mppt_chg_pwr_set), u8(d.chg_perm), i16(d.pv_temp),
        u16(d.pv_volt * 10), u16(d.pv_curr), u16(d.pv_pwr // 10),
        u16(d.bat_volt), u16(d.out_curr_centi_a), u16(d.pv_pwr // 10),
        i16(d.pcb_temp), u16(d.mppt_rx_err_u16),
    )


def pack_mppt_v11(d) -> bytes:
    """44B，输入 0.1V、输出固定 0"""
    head = struct.pack(
        '<BBIHHHBh',
        u8(d.mppt_state), 0, u32(d.mppt_err_u32), u16(0), u16(0),
        u16(d.mppt_chg_pwr_set), u8(d.chg_perm), i16(d.pv_temp),
    )
    body = struct.pack(
        '<BHHHHHHHHh',
        u8(d.mppt_in_type), u16(d.mppt_rx_err_u16),
        u16(d.pv_volt), u16(d.pv_curr), u16(d.pv_pwr),
        u16(0), u16(0), u16(0),
        u16(d.mppt_in_pwr_rating * 10), i16(d.pcb_temp),
    )
    return head + body + pack_task_debug(2, 1)


# ==============================================================================
# 0x10 USB / 0x12 DC
# ==============================================================================


def pack_usb_v1(d) -> bytes:
    """14B：电流 mA"""
    return struct.pack(
        '<hHhBBHHh',
        i16(d.usb_total_pwr), u16(0), i16(d.usb_in_curr * 100),
        u8(d.usb_err_u16 & 0xFF), u8(host_v1_state(d.usb_state)),
        u16(0), u16(0), i16(d.usb_temp),
    )


def pack_usb_v11(d) -> bytes:
    """19B"""
    return struct.pack(
        '<BHHHHHHHHh',
        u8(d.usb_state), u16(d.usb_err_u16), u16(0), u16(0),
        u16(d.usb_in_volt), u16(d.usb_in_curr), u16(d.usb_total_pwr),
        u16(d.usb_wireless_pwr), u16(d.usb_typec_pwr), i16(d.usb_temp),
    )


def pack_dc_v1(d) -> bytes:
    """12B：电流 mA"""
    return struct.pack(
        '<hhBBHHh',
        i16(d.dc_total_pwr), i16(d.dc_in_curr * 100), u8(d.dc_err_u8), u8(host_v1_state(d.dc_state)),
        u16(0), u16(0), i16(d.dc_temp),
    )


def pack_dc_v11(d) -> bytes:
    return struct.pack(
        '<BBHHHHHHHh',
        u8(d.dc_state), u8(d.dc_err_u8),
        u16(d.dc_in_volt), u16(d.dc_in_curr), u16(d.dc_out_volt), u16(d.dc_out_curr),
        u16(d.dc_total_pwr), u16(0), u16(0), i16(d.dc_temp),
    )


# ==============================================================================
# 0x14 System
# ==============================================================================


def pack_system_v1(d) -> bytes:
    """42B（32B + 10B）"""
    in_pwr, out_pwr, _ = d.get_net_power()
    body = struct.pack(
        '<HHhhhhHHBBBBBHHHHHB',
        u16(0), u16(0), i16(0),
        i16(d.sys_temp_max), i16(d.sys_temp_min), i16(d.sys_temp_board),
        u16(0), u16(d.init_finish),
        u8(d.sys_power_type), u8(0), u8(0), u8(d.chg_perm), u8(d.dsg_perm),
        u16(out_pwr), u16(in_pwr), u16(d.sys_err_code),
        u16(d.mppt_chg_pwr_set), u16(d.dcac_chg_pwr_set),
        u8(host_v1_state(d.sys_state)),
    )
    return body + pack_task_debug(1, 4)


def pack_system_v11(d) -> bytes:
    """41B（31B + 10B），01_Host分册_V1.1 §9：充电功率设置位于偏移 8~11，母线极值固定 0"""
    in_pwr, out_pwr, _ = d.get_net_power()
    body = struct.pack(
        '<BHBHB' + 'HH' + 'HHH' + 'hhh' + 'HHHH',
        u8(d.sys_state), u16(d.sys_err_code), u8(d.perm_byte), u16(d.init_finish),
        u8(d.sys_power_type),
        u16(d.mppt_chg_pwr_set), u16(d.dcac_chg_pwr_set),
        u16(0), u16(1800), u16(0),
        i16(d.sys_temp_max), i16(d.sys_temp_min), i16(d.sys_temp_board),
        u16(0), u16(0), u16(out_pwr), u16(in_pwr),
    )
    return body + pack_task_debug(1, 4)


# ==============================================================================
# 0x41 / 0x45
# ==============================================================================


def pack_chg_pwr_v1(pwr: int) -> bytes:
    return struct.pack('<H', u16(pwr))


def pack_chg_pwr_v11(obj: int, pwr: int) -> bytes:
    return bytes([u8(obj)]) + struct.pack('<H', u16(pwr))


def pack_cali_v1(result: int) -> bytes:
    return struct.pack('<H', u16(result))


# ==============================================================================
# 0x81 / 0x83 / 0xA1 / 0xA3 / 0xB3
# ==============================================================================


def pack_verinfo(d) -> bytes:
    """VerInfo_T（110B）"""
    return (pack_char_array(d.main_sw_ver, 32) + pack_char_array(d.build_date, 32) +
            pack_char_array(d.build_time, 32) + struct.pack('<H', 0xAAAA) +
            b''.join(struct.pack('<H', w) for w in d.uid_words))


def pack_bootinfo(d) -> bytes:
    """BootInfo_T（104B）"""
    return (pack_char_array(d.main_sw_ver, 32) + pack_char_array(d.build_date, 32) +
            pack_char_array(d.build_time, 32) +
            struct.pack('<IBBBB', u32(d.boot_cmd), u8(d.boot_app_state),
                        u8(d.boot_app_fault_cnt), u8(d.soc), 0x88))


def pack_app_mem_param(d, total: int) -> bytes:
    """AppMemParam_T：V1 191B / V1.1 187B"""
    body = (pack_verinfo(d) +
            struct.pack('<BBH', 0x8C, 0x88, 300) +               # LCD 4B
            struct.pack('<IBHHHH', 0, 60, 120, 120, 120, 420) +   # DC 13B
            struct.pack('<IBHHH', 0, 60, 240, 100, 420) +         # USB 11B
            struct.pack('<bbbbHH', 55, 60, 0, 5, 588, 400) +      # BMS 8B
            struct.pack('<IBHHH', 0, 65, 600, 150, 16000) +       # MPPT 11B
            struct.pack('<IBHHHHHHHHHHH', 0, 60, 420, 2200, 2600, 1800,
                        2000, 0, 100, 2400, 3000, 0, 0) +          # DCAC 27B
            struct.pack('<HbbHB', 0, 60, -10, 420, 0))            # SYS 7B
    return body[:total].ljust(total, b'\x00')


def pack_app_info(d, param: int) -> bytes:
    """0xB3（63B）：参数回显 + 版本 32 + 0D0A00 + 固件 24 + 0D0A00"""
    return (bytes([u8(param)]) + pack_char_array(d.main_sw_ver, 32) + b'\r\n\x00' +
            pack_char_array(d.main_sw_ver, 24) + b'\r\n\x00')


def pack_print_mask(mask: int) -> bytes:
    return struct.pack('<I', u32(mask))
