# -*- coding: utf-8 -*-
"""
host_codec.py - Host V2 / V2.1 载荷打包（严格对齐 01_Host分册_V2.md 与 V2.1 增量分册）

长度指纹（V2 / V2.1）：
  0x04 nB(1~8)  0x08 14B  0x0A 165|65B(V2) / 165B(V2.1)  0x0C 67B
  0x0E 44B      0x10 15B(V2) / 19B(V2.1)  0x12 18B  0x14 41B
  0x41 3B       0x45 3B(V2) / 2B(V2.1)    0x87 5B   0x89 1B

V1 / V1.1 为历史版本，字段布局见 01_Host分册_V1.md / V1.1.md，由 legacy_host_codec 提供。
"""

from __future__ import annotations

import struct

from .common import (
    STATE_QUERY_ORDER, DevState, InOutState, host_v1_state, i16, pack_char_array,
    pack_task_debug, pack_version_string_fixed, u16, u32, u8,
)

# ==============================================================================
# 0x04 模块状态（按状态查询偏移体系，返回 DevState_E 数组）
# ==============================================================================


def pack_module_states(d, offset: int, count: int) -> bytes:
    out = bytearray()
    for idx in range(offset, offset + count):
        key = STATE_QUERY_ORDER[idx] if idx < len(STATE_QUERY_ORDER) else None
        if key is None:
            out.append(0)
        elif key in ('dcac', 'dcac_chg'):
            st = d.dcac_dischg_state if key == 'dcac' else d.dcac_chg_state
            out.append(DevState.WORK if st == InOutState.WORK else DevState.SHUT_DOWN)
        else:
            out.append(u8(getattr(d, f'{key}_state', DevState.WORK)))
    return bytes(out)


# ==============================================================================
# 0x08 运行概览（14B）
# ==============================================================================


def pack_overview(d, v1: bool = False) -> bytes:
    st = host_v1_state if v1 else (lambda s: s)
    return struct.pack(
        '<BHhBBBBBBBBB',
        u8(st(d.sys_state)), u16(d.bat_volt), i16(d.bat_curr),
        u8(d.chg_perm), u8(d.dsg_perm),
        u8(st(d.usb_state)), u8(st(d.led_state)),
        u8(d.dcac_dischg_state), u8(st(d.dc_state)),
        u8(d.dcac_chg_state), u8(st(d.mppt_state)),
        u8(d.soc),
    )


# ==============================================================================
# 0x0A BMS 参数
# ==============================================================================


def _pack_devinfo(slot) -> bytes:
    """电池从机 20B：SOC H, volt H, curr h, cap H, cycle H, tmax h, tmin h, board h, err I"""
    return struct.pack(
        '<HHhHHhhhI',
        u16(slot.soc), u16(slot.volt), i16(slot.curr), u16(slot.cap), u16(0),
        i16(slot.temp_max), i16(slot.temp_min), i16(slot.temp_max + 3), u32(slot.err),
    )


def pack_bms(d, single_pack: bool) -> bytes:
    """单包 65B（1×20B）/ 主从 165B（6×20B）"""
    head = struct.pack(
        '<BQBBHHhh',
        u8(d.bms_state), u32(d.bms_host_err_u64 & 0xFFFFFFFF) |
        (u32((d.bms_host_err_u64 >> 32) & 0xFFFFFFFF) << 32),
        u8(d.work_state), u8(d.perm_byte),
        u16(0), u16(1800),
        i16(d.bat_temp_max), i16(d.bat_temp_min),
    )
    body = struct.pack(
        '<HhHHHHBBH',
        u16(d.soc), i16(d.bat_curr), u16(d.chg_full_min), u16(d.dsg_empty_min),
        u16(d.mppt_chg_pwr_set), u16(2200),
        u8(d.para_online_num), u8(d.para_online_num), u16(d.state_t),
    )
    count = 1 if single_pack else 6
    devinfo = b''.join(_pack_devinfo(d.para_slots[i]) for i in range(count))
    return head + body + devinfo + pack_task_debug(2, 3)


# ==============================================================================
# 0x0C DCAC（67B = 15B + 42B + 10B）
# ==============================================================================


def pack_dcac(d) -> bytes:
    head = struct.pack(
        '<BIBBBBHHh',
        u8(d.dcac_state), u32(d.dcac_err_u32),
        u8(d.dcac_chg_state), u8(d.dcac_dischg_state), u8(0), u8(0x03),
        u16(0), u16(0), i16(d.dcac_temp_max),
    )
    body = struct.pack(
        '<HHHHHHHHHHHHhHhhHHHHH',
        u16(d.ac_in_volt), u16(d.ac_in_curr), u16(d.ac_in_pwr), u16(d.ac_in_pwr),
        u16(d.ac_in_freq),
        u16(d.ac_out_volt), u16(d.ac_out_curr), u16(d.ac_out_pwr), u16(d.ac_out_freq),
        u16(d.dcac_in_pwr_rating), u16(0), u16(0),
        i16(d.dcac_chg_pwr_set), u16(d.dcac_in_pwr_rating),
        i16(d.dcac_temp_max), i16(d.dcac_temp_min),
        u16(0x0100 if d.dcac_dischg_state == InOutState.WORK else 0),
        u16(d.dcac_rx_errs[0]), u16(d.dcac_rx_errs[1]),
        u16(d.dcac_rx_errs[2]), u16(d.dcac_rx_errs[3]),
    )
    return head + body + pack_task_debug(2, 5)


# ==============================================================================
# 0x0E MPPT（44B = 15B + 19B + 10B）
# ==============================================================================


def pack_mppt(d) -> bytes:
    head = struct.pack(
        '<BBIHHHBh',
        u8(d.mppt_state), u8(d.mppt_work_mode), u32(d.mppt_err_u32),
        u16(0), u16(0), u16(d.mppt_chg_pwr_set), u8(d.chg_perm), i16(d.pv_temp),
    )
    body = struct.pack(
        '<BHHHHHHHHh',
        u8(d.mppt_in_type), u16(d.mppt_rx_err_u16),
        u16(d.pv_volt), u16(d.pv_curr), u16(d.pv_pwr),
        u16(d.bat_volt // 10), u16(d.out_curr_centi_a),      # 输出电压单位 0.1V
        u16(d.pv_pwr), u16(d.mppt_in_pwr_rating * 10), i16(d.pv_temp),
    )
    return head + body + pack_task_debug(2, 1)


# ==============================================================================
# 0x10 USB（V2 15B / V2.1 19B）
# ==============================================================================


def pack_usb_v2(d) -> bytes:
    return struct.pack(
        '<BHHHHHHh',
        u8(d.usb_state), u16(d.usb_err_u16), u16(0), u16(0),
        u16(d.usb_in_volt), u16(d.usb_in_curr), u16(d.usb_total_pwr), i16(d.usb_temp),
    )


def pack_usb_v21(d) -> bytes:
    return struct.pack(
        '<BHHHHHHHHh',
        u8(d.usb_state), u16(d.usb_err_u16), u16(0), u16(0),
        u16(d.usb_in_volt), u16(d.usb_in_curr), u16(d.usb_total_pwr),
        u16(d.usb_wireless_pwr), u16(d.usb_typec_pwr), i16(d.usb_temp),
    )


# ==============================================================================
# 0x12 DC 12V（18B）
# ==============================================================================


def pack_dc(d) -> bytes:
    return struct.pack(
        '<BBHHHHHHHh',
        u8(d.dc_state), u8(d.dc_err_u8),
        u16(d.dc_in_volt), u16(d.dc_in_curr), u16(d.dc_out_volt), u16(d.dc_out_curr),
        u16(d.dc_total_pwr), u16(0), u16(0), i16(d.dc_temp),
    )


# ==============================================================================
# 0x14 System（41B = 31B + 10B）
# ==============================================================================


def pack_system(d) -> bytes:
    in_pwr, out_pwr, _ = d.get_net_power()
    body = struct.pack(
        '<BHBHBHHHHHhhhHHHH',
        u8(d.sys_state), u16(d.sys_err_code), u8(d.perm_byte), u16(d.init_finish),
        u8(d.sys_power_type),
        u16(d.mppt_chg_pwr_set), u16(d.dcac_chg_pwr_set), u16(0), u16(1800), u16(0),
        i16(d.sys_temp_max), i16(d.sys_temp_min), i16(d.sys_temp_board),
        u16(d.sys_bus_volt_max * 10), u16(d.sys_bus_volt_min * 10), u16(out_pwr), u16(in_pwr),
    )
    return body + pack_task_debug(1, 4)


# ==============================================================================
# 0x41 / 0x45 / 0x87 / 0x89
# ==============================================================================


def pack_chg_pwr_ack(obj: int, pwr: int) -> bytes:
    return bytes([u8(obj)]) + struct.pack('<H', u16(pwr))


def pack_cali_ack_v2(obj: int, result: int) -> bytes:
    return bytes([u8(obj)]) + struct.pack('<H', u16(result))


def pack_cali_ack_v21(result: int) -> bytes:
    return struct.pack('<h', i16(result))


def pack_print_ack(obj: int, mask: int) -> bytes:
    return bytes([u8(obj)]) + struct.pack('<I', u32(mask))


def pack_sys_set_ack(result: int) -> bytes:
    return bytes([u8(result)])


# ==============================================================================
# 0x81 记忆参数
# ==============================================================================


def pack_mem_ack(key: bytes, data: bytes) -> bytes:
    return bytes(key) + data


def pack_mem_err(err: int) -> bytes:
    """0x81 失败：1 字节 int8；0x83：1 字节结果码"""
    return struct.pack('<b', max(-128, min(127, int(err))))


def pack_host_ver_string(sw: str, hw: str) -> bytes:
    """V2.1 固定 54B：char[32] + 0D0A00 + char[16] + 0D0A00"""
    return pack_version_string_fixed(sw, hw, 32, 16)
