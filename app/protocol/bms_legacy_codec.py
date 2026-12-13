# -*- coding: utf-8 -*-
"""
bms_legacy_codec.py - BMS V1 / V2 载荷打包

V2 与 V3 的多数载荷结构一致（0x0E 29B、0x14 52B、0x18 19+7N、0x1A 37B、
0x1C 57B、0x1E 78B、0xB1 27B），差异集中在：
  0x08 外部 21B（功率 0.1W）     0x0A 65B（无协议选择字节、容量 As）
  0x41 外部 2B / 内部 3B         0x45 2B（u16）
V1 结构差异更大：0x08 外部 20B、0x0A 66B、0x0E 26B、0x14 47B、
  0x18 24+7N、0x1C 52B、0x41 2B、0x45 2B、0x80 110B、0x8A 87B、0x8C 48B。

S 型从机仅 0x14 / 0x18 有独立字段表（V1 32B/21B，V2 17B）；其余指令沿用 M 型布局。
V2 分册未给出 S 型 0x14 字段表，暂按 M 型 52B 输出，待实测样本修正。
"""

from __future__ import annotations

import struct

from .common import i16, pack_char_array, pack_task_debug, u16, u32, u8
from . import bms_codec as v3


# ==============================================================================
# 0x08 外部链路
# ==============================================================================


def pack_overview_v2(d) -> bytes:
    """21B，功率单位 0.1W"""
    return struct.pack(
        '<BBHhhhBBBBBBfB',
        u8(d.bms_state), 0, u16(d.bat_volt), i16(d.bat_curr), i16(d.bat_curr),
        i16(int(d.bat_volt * d.bat_curr / 1000)),
        u8(d.chg_mos_state), u8(d.dsg_mos_state), u8(d.limit_curr_on),
        u8(d.chg_perm), u8(d.dsg_perm), u8(d.soc),
        float(d.full_cap_ah * 10), u8(d.thermal_state),
    )


def pack_overview_v1(d) -> bytes:
    """20B：并机状态 + 满充容量（0.1Ah）

    S 型仅语义不同（汇总电流=本机电流、许可取本机、容量=fRealCap/360），
    单机仿真下取值与 M 型一致，共用同一布局。
    """
    return struct.pack(
        '<BBHhhhBBBBBBf',
        u8(d.bms_state), u8(d.para_work_state), u16(d.bat_volt), i16(d.bat_curr),
        i16(d.bat_curr), i16(int(d.bat_volt * d.bat_curr / 10000)),
        u8(d.chg_mos_state), u8(d.dsg_mos_state), u8(d.limit_curr_on),
        u8(d.chg_perm), u8(d.dsg_perm), u8(d.soc),
        float(d.full_cap_ah * 10),
    )


def pack_overview_v1_internal(d, para_type: int) -> bytes:
    """V1 内部链路（02_BMS分册_V1 §3.2）：0x00→30B / 0x01→110B(6×16B) / 0x02→16B MPPT"""
    if para_type == 0x02:
        return pack_mppt_v1(d)[:16]
    head = struct.pack(
        '<HhHHHBBH',
        u16(d.soc), i16(d.bat_curr), u16(d.chg_full_min), u16(d.dsg_empty_min),
        u16(d.mppt_chg_pwr_set), u8(d.para_online_num), 1, u16(d.state_t),
    )
    count = 1 if para_type == 0x00 else 6
    body = b''.join(_devinfo16(d.para_slots[i]) for i in range(count))
    return head + body


def _devinfo16(slot) -> bytes:
    return struct.pack('<HHhHHhhH', u16(slot.soc), u16(slot.volt), i16(slot.curr),
                       u16(slot.cap), u16(0), i16(slot.temp_max), i16(slot.temp_min),
                       u16(slot.err & 0xFFFF))


def _devinfo18(slot) -> bytes:
    """BMS V2 附录A 旧协议每台 18B（含板载最高温与 16 位 LegacyErrCode_U）"""
    return struct.pack('<HHhHHhhhH', u16(slot.soc), u16(slot.volt), i16(slot.curr),
                       u16(slot.cap), u16(0), i16(slot.temp_max), i16(slot.temp_min),
                       i16(slot.temp_max + 3), u16(slot.err & 0xFFFF))


def pack_overview_v2_legacy_internal(d, para_type: int) -> bytes:
    """BMS V2 内部链路旧协议兼容（附录A）：0x00→33B / 0x01→123B(6×18B) / 0x02→20B MPPT"""
    if para_type == 0x02:
        return bytes([0x02]) + v3.pack_mppt(d)[:19]
    head = struct.pack(
        '<BHhHHHBBH',
        u8(para_type), u16(d.soc), i16(d.bat_curr), u16(d.chg_full_min),
        u16(d.dsg_empty_min), u16(d.mppt_chg_pwr_set),
        u8(d.para_online_num), u8(d.para_online_num), u16(d.state_t),
    )
    count = 1 if para_type == 0x00 else 6
    body = b''.join(_devinfo18(d.para_slots[i]) for i in range(count))
    return head + body


# ==============================================================================
# 0x0A
# ==============================================================================


def pack_bms_param_v2(d) -> bytes:
    """65B：无协议选择字节，容量 As"""
    return struct.pack(
        '<BIBHHHhhhHHHHHfBHfffff',
        u8(d.work_state), u32(d.bms_ext_err_u32), u8(d.perm_byte),
        u16(d.cell_max_mv), u16(d.cell_min_mv), u16(d.bat_volt), i16(d.bat_curr),
        i16(d.bat_temp_max), i16(d.bat_temp_min), u16(d.soc),
        u16(d.dsg_empty_min), u16(d.chg_full_min), u16(2200), u16(d.mppt_chg_pwr_set),
        float(d.full_cap_as), u8(d.bat_state), u16(d.cycle_cnt),
        float(d.soc), 0.0, float(d.chg_cap_as), float(d.dsg_cap_as), float(d.full_cap_as),
    ) + pack_task_debug(3, 5)


def pack_bms_param_v1(d) -> bytes:
    """66B：含充电通道，容量 As"""
    return struct.pack(
        '<BBBBIBHHHhhhHHHHfBHfffff',
        u8(d.chg_channel), u8(d.work_state), u8(d.chg_mos_state), u8(d.dsg_mos_state),
        u32(d.bms_ext_err_u32), u8(d.perm_byte),
        u16(d.cell_max_mv), u16(d.cell_min_mv), u16(d.bat_volt), i16(d.bat_curr),
        i16(d.bat_temp_max), i16(d.bat_temp_min), u16(d.soc),
        u16(d.dsg_empty_min), u16(d.chg_full_min), u16(d.mppt_chg_pwr_set),
        float(d.full_cap_as), u8(d.bat_state), u16(d.cycle_cnt),
        float(d.soc), 0.0, float(d.chg_cap_as), float(d.dsg_cap_as), float(d.full_cap_as),
    ) + pack_task_debug(3, 5)


# ==============================================================================
# 0x0E（V1 26B / V2 复用 V3 29B）
# ==============================================================================


def pack_mppt_v1(d) -> bytes:
    return struct.pack(
        '<6HhH',
        u16(d.pv_volt * 10), u16(d.pv_curr), u16(d.pv_pwr // 10),
        u16(d.bat_volt), u16(d.out_curr_centi_a), u16(d.pv_pwr // 10),
        i16(d.pcb_temp * 10), u16(d.mppt_rx_err_u16),
    ) + pack_task_debug(2, 1)


# ==============================================================================
# 0x14（V1 M 47B / S 32B；V2 复用 V3 52B）
# ==============================================================================


def pack_system_v1(d) -> bytes:
    in_pwr, out_pwr, _ = d.get_net_power()
    head = struct.pack(
        '<HHhhh' + 'H' * 6 + 'BH B'.replace(' ', ''),
        u16(0), u16(1800), i16(d.sys_temp_max), i16(d.sys_temp_min),
        i16(d.sys_temp_board), u16(d.sys_bus_volt_max * 10),
        u16(d.sys_bus_volt_min * 10), u16(out_pwr), u16(in_pwr), u16(0),
        u16(d.init_finish), u8(d.sys_power_type), u16(d.sys_err_code), u8(d.sys_state),
    )
    return head + pack_task_debug(1, 4) + bytes([u8(d.host_state)]) + pack_task_debug(4, 2)


def pack_system_v1_slave(d) -> bytes:
    """S 型 32B = SysInfo_T 22 + 系统任务 10；无 usVoltMax/Min，无 Host 状态与任务块"""
    in_pwr, out_pwr, _ = d.get_net_power()
    head = struct.pack(
        '<HHhhhHHHHBH',
        u16(0), u16(1800), i16(d.sys_temp_max), i16(d.sys_temp_min),
        i16(d.sys_temp_board), u16(out_pwr), u16(in_pwr), u16(0),
        u16(d.init_finish), u8(d.sys_power_type), u16(d.sys_err_code),
    ) + bytes([u8(d.sys_state)])
    return head + pack_task_debug(1, 4)


# ==============================================================================
# 0x18（V1 M 24+7N / S 21B；V2 M 19+7N / S 17B）
# ==============================================================================


def pack_para_task_v1(d) -> bytes:
    online = [s for s in d.para_slots if s.online][:10]
    head = struct.pack(
        '<BBIIBBB' + 'B',
        u8(d.para_work_state), u8(d.para_mode), u32(0), u32(0),
        u8(len(online)), u8(d.para_dev_state), u8(d.soc), u8(d.perm_byte),
    ) + pack_task_debug(5, 1)
    body = b''
    for slot in online:
        body += struct.pack('<BBBHh', u8(slot.dev_id), u8(slot.soc), u8(slot.state),
                            u16(slot.volt), i16(slot.curr))
    return head + body


def pack_para_task_v1_slave(d) -> bytes:
    """S 型 21B：eWorkState + NeedOff/NeedOffCnt(u32 仅低 8 位有效) + ucDestID + eDevState"""
    return struct.pack(
        '<BIIBB',
        u8(d.para_work_state), u32(0), u32(0), u8(d.para_self_id), u8(d.para_dev_state),
    ) + pack_task_debug(5, 1)


def pack_para_task_v2_slave(d) -> bytes:
    """S 型 17B：eDevState + eWorkState + ucDestID + 自动关机计时/时间（无许可、无在线数组）"""
    return struct.pack(
        '<BBBHH',
        u8(d.para_dev_state), u8(d.para_work_state), u8(d.para_self_id),
        u16(0), u16(1800),
    ) + pack_task_debug(5, 1)


# ==============================================================================
# 0x1C（V1 52B；V2 复用 V3 57B）
# ==============================================================================


def pack_afe_task_v1(d) -> bytes:
    """52B = AFE_T 42 + 10"""
    return (struct.pack('<Hhhhh', u16(d.bat_volt), i16(d.bat_curr),
                        i16(d.cell_temps_c[0]), i16(d.cell_temps_c[1]),
                        i16(d.cell_temps_c[2])) +
            b''.join(struct.pack('<H', u16(v)) for v in d.cell_volts_mv) +
            pack_task_debug(6, 2))


# ==============================================================================
# 0x41 / 0x45
# ==============================================================================


def pack_chg_pwr_ext(pwr: int) -> bytes:
    return struct.pack('<H', u16(pwr))


def pack_chg_pwr_int(obj: int, pwr: int) -> bytes:
    return bytes([u8(obj)]) + struct.pack('<H', u16(pwr))


def pack_cali_u16(result: int) -> bytes:
    return struct.pack('<H', u16(result))


# ==============================================================================
# V1 记忆参数（0x80 / 0x8A / 0x8C）
# ==============================================================================


def pack_app_mem_param_v1(d) -> bytes:
    """tAppMemParam（110B）= VerInfo_T"""
    return (pack_char_array(d.bms_sw_ver, 32) + pack_char_array(d.build_date, 32) +
            pack_char_array(d.build_time, 32) + struct.pack('<H', 0xAAAA) +
            b''.join(struct.pack('<H', w) for w in d.uid_words))


def pack_afe_mem_param_v1(d) -> bytes:
    """tAFE_MemParam（87B）"""
    return (bytes([0x00, 0x00, 0x00]) +
            struct.pack('<8H', 3650, 3450, 10, 2500, 2800, 10, 3400, 30) +
            struct.pack('<bbH', 60, 55, 100) + struct.pack('<bbH', 0, 5, 100) +
            struct.pack('<bbH', 65, 60, 100) + struct.pack('<bbH', -5, 0, 100) +
            struct.pack('<8H', 200, 10, 300, 10, 500, 20, 200, 10) +
            struct.pack('<16H', *([0] * 16)) +
            struct.pack('<hh', 0, 0))


def pack_bms_prot_v1(d) -> bytes:
    """tBmsProtMemParam（48B）"""
    return (struct.pack('<6H', 3650, 3450, 10, 2500, 2800, 10) +
            struct.pack('<bbH', 60, 55, 10) + struct.pack('<bbH', 0, 5, 10) +
            struct.pack('<bbH', 65, 60, 10) + struct.pack('<bbH', -5, 0, 10) +
            struct.pack('<bbH', 60, 55, 10) + struct.pack('<bbH', 0, 5, 10) +
            struct.pack('<3H', 120, 100, 10) + struct.pack('<hhH', -150, -120, 10))


# ==============================================================================
# 0xB1（V1 25B / V2 复用 V3 27B）
# ==============================================================================


def pack_test_param_v1(d) -> bytes:
    return struct.pack(
        '<hhHHHHIB' + 'HhhH',
        i16(d.bat_temp_min), i16(d.bat_temp_max), u16(d.cell_min_mv), u16(d.cell_max_mv),
        u16(d.init_finish), u16(d.sys_err_code), u32(d.bms_ext_err_u32),
        u8(0 if d.dsg_mos_state == 5 else 1),
        u16(d.bat_volt // 10), i16(d.bat_temp_max), i16(d.mos_temp_c), u16(0),
    )


# ==============================================================================
# 0xB3（V1 内部 APP 信息 64B）
# ==============================================================================


def pack_app_info_v1(d, param: int) -> bytes:
    return (bytes([u8(param)]) + pack_char_array(d.bms_sw_ver, 32) + b'\r\n\x00' +
            pack_char_array(d.bms_sw_ver, 25) + b'\r\n\x00')
