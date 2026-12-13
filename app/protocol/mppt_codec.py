# -*- coding: utf-8 -*-
"""
mppt_codec.py - MPPT V1 载荷打包（对齐 06_MPPT分册_V1）

MPPT 专用任务块 10B 与公共 TaskDebug_T 顺序不同：
  ID(1) + 入参(2) + 步骤(1) + StepWait(2) + StepRep(2) + TaskWait(2)

长度指纹：0x08 20B / 0x0A 64B / 0x0E 26B / 0x14 51B
          0x41 2B / 0x81 111B / 0x87 5B / 0x8D 48B / 0xB1 25B / 0xEE 16B
"""

from __future__ import annotations

import struct

from .common import DevState, InOutState, i16, pack_char_array, u16, u32, u8


def pack_task(task_id: int = 0, in_param: int = 0, step: int = 0,
              step_wait: int = 0, step_rep: int = 0, task_wait: int = 0) -> bytes:
    """MPPT 任务块（10B）：ID, 入参, 步骤, StepWait, StepRep, TaskWait"""
    return struct.pack('<BHBHHH', u8(task_id), u16(in_param), u8(step),
                       u16(step_wait), u16(step_rep), u16(task_wait))


def pack_task_tail(task_id: int = 0, in_param: int = 0, step: int = 0,
                   step_wait: int = 0, step_rep: int = 0, task_wait: int = 0) -> bytes:
    """0x14 中"任务 ID 之后的 9 字节" """
    return struct.pack('<HBHHH', u16(in_param), u8(step),
                       u16(step_wait), u16(step_rep), u16(task_wait))


# ==============================================================================
# 0x08 系统概览（20B）
# ==============================================================================


def pack_overview(d) -> bytes:
    remain_ah = int(d.full_cap_ah * d.soc / 100)
    return struct.pack(
        '<BBHhhhBBBBBBHH',
        u8(d.mppt_state), u8(d.work_state), u16(d.bat_volt), i16(d.bat_curr),
        # 06_MPPT分册_V1 §3 标注系统功率单位 0.01W（int16 超 ±327.67W 时由 i16 钳位）
        i16(d.bat_curr), i16(int(d.bat_volt * d.bat_curr / 100)),
        u8(d.chg_mos_state), u8(d.dsg_mos_state), u8(d.limit_curr_on),
        u8(d.chg_perm), u8(d.dsg_perm), u8(d.soc),
        u16(remain_ah * 10), u16(int(d.full_cap_ah * 10)),
    )


# ==============================================================================
# 0x0A 电池遥测（64B）
# ==============================================================================


def pack_battery(d) -> bytes:
    return struct.pack(
        '<BBBBIB' + 'HHHh' + 'hh' + 'HHH' + 'fBH' + 'fffff',
        u8(d.chg_channel), u8(d.work_state), u8(d.chg_mos_state), u8(d.dsg_mos_state),
        u32(d.bms_ext_err_u32), u8(d.perm_byte),
        u16(d.cell_max_mv), u16(d.cell_min_mv), u16(d.bat_volt), i16(d.bat_curr),
        i16(d.bat_temp_max), i16(d.bat_temp_min),
        u16(d.soc), u16(d.dsg_empty_min), u16(d.chg_full_min),
        float(d.full_cap_as), u8(d.bat_state), u16(d.cycle_cnt),
        float(d.soc), 0.0, float(d.chg_cap_as), float(d.dsg_cap_as), float(d.full_cap_as),
    ) + pack_task(2, 0, 3)


# ==============================================================================
# 0x0E MPPT 输入输出（26B）
# ==============================================================================


def pack_mppt_io(d) -> bytes:
    return struct.pack(
        '<8h',
        i16(d.pv_volt * 10), i16(d.pv_curr), i16(d.pv_pwr // 10),
        i16(d.bat_volt), i16(d.out_curr_centi_a), i16(d.pv_pwr // 10),
        i16(d.pcb_temp), i16(d.mppt_rx_err_u16),
    ) + pack_task(2, 0, 3)


# ==============================================================================
# 0x14 系统参数（51B）
# ==============================================================================


def pack_system(d) -> bytes:
    in_pwr, out_pwr, _ = d.get_net_power()
    head = struct.pack(
        '<HHhhh' + 'H' * 6 + 'BHBB',
        0, 0, i16(d.sys_temp_max), i16(d.sys_temp_min), i16(d.sys_temp_board),
        u16(d.sys_bus_volt_max * 10), u16(d.sys_bus_volt_min * 10),
        u16(out_pwr), u16(in_pwr), 0, u16(d.init_finish),
        u8(d.sys_power_type), u16(d.sys_err_code), u8(d.sys_state),
        u8(d.sys_task_id),
    )
    return (head + pack_task_tail(d.sys_task_id) + b'\x00' * 4 +
            bytes([u8(d.host_state)]) + bytes([u8(d.comm_task_id)]) +
            pack_task_tail(d.comm_task_id))


# ==============================================================================
# 0x41 设置充电功率（2B，无对象字节）
# ==============================================================================


def pack_chg_pwr(pwr: int) -> bytes:
    return struct.pack('<H', u16(pwr))


# ==============================================================================
# 0x81 版本与初始化信息（111B）
# ==============================================================================


def pack_version_info(d) -> bytes:
    return (bytes([0x00]) + pack_char_array(d.mppt_sw_ver, 32) +
            pack_char_array(d.build_date, 32) + pack_char_array(d.build_time, 32) +
            struct.pack('<H', 0xAAAA) +
            b''.join(struct.pack('<H', w) for w in d.uid_words))


# ==============================================================================
# 0x87 / 0x85 Print
# ==============================================================================


def pack_print_ack(obj: int, mask: int) -> bytes:
    return bytes([u8(obj)]) + struct.pack('<I', u32(mask))


# ==============================================================================
# 0x8D 电池保护记忆参数（48B，延时字段均为 1 字节）
# ==============================================================================


def pack_protect_param(d) -> bytes:
    part1 = (struct.pack('<HHB', 3650, 3450, 5) +      # OV/OVR/OVDT
             struct.pack('<HHB', 3000, 3010, 5) +      # UV/UVR/UVDT
             struct.pack('<HHB', 3600, 3594, 5) +      # CFV/CFVR/CFVDT
             struct.pack('<HHB', 2700, 2710, 5))       # DCIV/DCIVR/DCIVDT
    part2 = (struct.pack('<bbB', 60, 55, 5) +          # 板载过温
             struct.pack('<bbB', 0, 5, 5) +            # 板载低温
             struct.pack('<bbB', 60, 55, 5) +          # 充电过温
             struct.pack('<bbB', 0, 5, 5) +            # 充电低温
             struct.pack('<bbB', 60, 55, 5) +          # 放电过温
             struct.pack('<bbB', 0, 5, 5))             # 放电低温
    part3 = (struct.pack('<HHB', 1000, 900, 5) +       # 充电过流
             struct.pack('<hhB', 1000, 900, 5))        # 放电过流
    return part1 + part2 + part3


# ==============================================================================
# 0xB1 测试参数（25B）
# ==============================================================================


def pack_test_param(d) -> bytes:
    return struct.pack(
        '<hhHHHHIB' + 'Hhhh',
        i16(d.bat_temp_min), i16(d.bat_temp_max), u16(d.cell_min_mv), u16(d.cell_max_mv),
        u16(d.init_finish), u16(d.sys_err_code), u32(d.bms_ext_err_u32),
        u8(1 if d.bat_curr < -20 else 0),
        u16(d.bat_volt // 10), i16(d.bat_temp_max), i16(d.mos_temp_c), i16(d.bat_curr),
    )


# ==============================================================================
# 0xEE 调试绘图（16B，主动上报 4×float）
# ==============================================================================


def pack_plot(d) -> bytes:
    return struct.pack(
        '<4f',
        d.pv_volt / 10.0, d.pv_curr / 100.0,
        d.bat_volt / 100.0, d.out_curr_centi_a / 100.0,
    )
