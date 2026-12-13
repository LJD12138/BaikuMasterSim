# -*- coding: utf-8 -*-
"""
bms_codec.py - BMS V3 载荷打包（对齐 02_BMS分册_V3）

长度指纹：
  0x08 外部 21B / 内部 0x10 37B、0x11 137B
  0x0A V1 65B / V2 56B      0x0E 29B      0x14 52B
  0x18 19+7N                0x1A 37B      0x1C 57B    0x1E 78B
  0x41 3B                   0x45 3B       0xB1 27B
  0xD1/0xD3 4B              0xD7 102B/6B  0xD8 16+n B
"""

from __future__ import annotations

import struct

from .common import (
    BatState, InOutState, MpptWorkMode, i16, pack_task_debug, u16, u32, u8,
)

# ==============================================================================
# 0x08 系统概览
# ==============================================================================


def pack_overview_external(d) -> bytes:
    """外部链路 21B"""
    return struct.pack(
        '<BBHhhhBBBBBBfB',
        u8(d.bms_state), 0, u16(d.bat_volt), i16(d.bat_curr), i16(d.bat_curr),
        i16(int(d.bat_volt * d.bat_curr / 10000)),
        u8(d.chg_mos_state), u8(d.dsg_mos_state), u8(d.limit_curr_on),
        u8(d.chg_perm), u8(d.dsg_perm), u8(d.soc),
        float(d.full_cap_ah * 10), u8(d.thermal_state),
    )


def _pack_para_slot_20(slot) -> bytes:
    return struct.pack(
        '<HHhHHhhhI',
        u16(slot.soc), u16(slot.volt), i16(slot.curr), u16(slot.cap), u16(0),
        i16(slot.temp_max), i16(slot.temp_min), i16(slot.temp_max + 3), u32(slot.err),
    )


def pack_overview_internal(d, para_type: int) -> bytes:
    """内部链路：0x11 主从 137B / 0x10 单包 37B"""
    head = struct.pack(
        '<BHhHHHHBBH',
        u8(para_type), u16(d.soc), i16(d.bat_curr), u16(d.chg_full_min),
        u16(d.dsg_empty_min), u16(d.mppt_chg_pwr_set), u16(2200),
        u8(d.para_online_num), u8(d.para_online_num), u16(d.state_t),
    )
    count = 6 if para_type == 0x11 else 1
    body = b''.join(_pack_para_slot_20(d.para_slots[i]) for i in range(count))
    return head + body


# ==============================================================================
# 0x0A BMS 参数（外部链路）
# ==============================================================================


def pack_bms_param_v1(d) -> bytes:
    """V1 65B"""
    head = struct.pack(
        '<BIBHHHhhhHHHHHfBHfffff',
        u8(d.work_state), u32(d.bms_ext_err_u32), u8(d.perm_byte),
        u16(d.cell_max_mv), u16(d.cell_min_mv), u16(d.bat_volt), i16(d.bat_curr),
        i16(d.bat_temp_max), i16(d.bat_temp_min), u16(d.soc),
        u16(d.dsg_empty_min), u16(d.chg_full_min), u16(2200), u16(d.mppt_chg_pwr_set),
        float(d.full_cap_ah), u8(d.bat_state), u16(d.cycle_cnt),
        float(d.soc), 0.0, float(d.chg_cap_as), float(d.dsg_cap_as), float(d.full_cap_as),
    )
    return head + pack_task_debug(3, 5)


def pack_bms_param_v2(d) -> bytes:
    """V2 56B"""
    return struct.pack(
        '<BBBBIHhHHhh' + 'H' * 8 + 'IHHBB',
        2, u8(d.work_state), u8(d.bat_state), u8(d.perm_byte), u32(d.bms_ext_err_u32),
        u16(d.bat_volt), i16(d.bat_curr), u16(d.cell_max_mv), u16(d.cell_min_mv),
        i16(d.bat_temp_max), i16(d.bat_temp_min), u16(d.mppt_chg_pwr_set), u16(2200),
        u16(d.soc), u16(d.algo_soc_avg), u16(d.algo_soc_min), u16(d.algo_soc_max),
        u16(d.algo_soh), u16(int(d.full_cap_ah * 10)),
        u32(d.cycle_cnt), u16(d.dsg_empty_min), u16(d.chg_full_min),
        u8(d.ocv_cal_active), u8(d.algo_degraded),
    ) + pack_task_debug(3, 5)


# ==============================================================================
# 0x0E 内置 MPPT（29B）
# ==============================================================================


def pack_mppt(d) -> bytes:
    return struct.pack(
        '<B' + 'H' * 8 + 'h',
        u8(d.mppt_in_type), u16(d.mppt_rx_err_u16),
        u16(d.pv_volt), u16(d.pv_curr), u16(d.pv_pwr),
        u16(d.bat_volt // 10), u16(d.out_curr_centi_a), u16(d.pv_pwr),
        u16(d.mppt_in_pwr_rating * 10), i16(d.pv_temp),
    ) + pack_task_debug(2, 1)


# ==============================================================================
# 0x14 System（52B）
# ==============================================================================


def pack_system(d) -> bytes:
    in_pwr, out_pwr, _ = d.get_net_power()
    # BMS 0x14 偏移 4 许可编码：bit0~1 充电通道，bit2 放电许可（与 Host 侧不同）
    bms_perm = (d.chg_channel & 0x03) | (0x04 if d.dsg_perm else 0)
    body = struct.pack(
        '<BHBHB' + 'HHH' + 'hhh' + 'HHHHHH',
        u8(d.sys_state), u16(d.sys_err_code), u8(bms_perm), u16(d.init_finish),
        u8(d.sys_power_type),
        u16(0), u16(1800), u16(0),
        i16(d.sys_temp_max), i16(d.sys_temp_min), i16(d.sys_temp_board),
        u16(d.sys_bus_volt_max * 10), u16(d.sys_bus_volt_min * 10),
        u16(out_pwr), u16(in_pwr), u16(d.mppt_chg_pwr_set), u16(2200),
    )
    return (body + pack_task_debug(1, 4) + bytes([u8(d.host_state)]) +
            pack_task_debug(4, 2))


# ==============================================================================
# 0x18 并机任务（19 + 7N）
# ==============================================================================


def pack_para_task(d) -> bytes:
    online = [s for s in d.para_slots if s.online]
    head = struct.pack(
        '<BBBB BHH'.replace(' ', ''),
        u8(d.para_dev_state), u8(d.para_work_state), u8(d.para_mode),
        u8(d.perm_byte), u8(len(online)), u16(0), u16(1800),
    ) + pack_task_debug(5, 1)
    body = b''
    for slot in online:
        body += struct.pack('<BBBHh', u8(slot.dev_id), u8(slot.soc), u8(slot.state),
                            u16(slot.volt), i16(slot.curr))
    return head + body


# ==============================================================================
# 0x1A 并机接收记录（37B）
# ==============================================================================


def pack_para_record(slot) -> bytes:
    return struct.pack(
        '<B12sBBHHHHHIbbHHh',
        0xAA, bytes(slot.uid), u8(slot.soc), u8(slot.state), u16(slot.volt),
        i16(slot.curr), u16(slot.cap), u16(slot.max_chg_pwr), u16(slot.max_dsg_pwr),
        u32(slot.err), max(-128, min(127, slot.temp_max)), max(-128, min(127, slot.temp_min)),
        u16(slot.cell_max_mv), u16(slot.cell_min_mv), i16(slot.use_time),
    )


# ==============================================================================
# 0x1C AFE 任务（57B）
# ==============================================================================


def pack_afe_task(d) -> bytes:
    return struct.pack(
        '<BHBB' + 'H' * 17 + 'hhhh',
        u8(d.afe_state), u16(d.afe_err_u16), u8(d.chg_mos_state), u8(d.dsg_mos_state),
        u16(d.bat_volt),
        *[u16(v) for v in d.cell_volts_mv],
        i16(d.cadc_curr), i16(d.cell_temps_c[0]), i16(d.cell_temps_c[1]),
        i16(d.cell_temps_c[2]),
    ) + pack_task_debug(6, 2)


# ==============================================================================
# 0x1E AFE 采集寄存器镜像（78B）
# ==============================================================================


def pack_afe_regs(d, v1_bal_be: bool = False) -> bytes:
    """78B：前 25B 写寄存器 + 后 53B 读寄存器；V1 均衡位图(p[27:29])为高字节在前"""
    write_regs = (
        bytes([0x00, 0x00, 0x00]) +                     # SCONF1~3
        struct.pack('<8H', 3650, 3450, 10, 2500, 2800, 10, 3400, 30) +
        struct.pack('<bbH', 60, 55, 100) +              # COT/COTR/DT
        bytes([0x00, 0x05])
    )
    bal_fmt = '>H' if v1_bal_be else '<H'
    read_regs = (
        bytes([0x25, 0x01]) +
        struct.pack(bal_fmt, u16(d.bal_state)) +
        struct.pack('<HBB', u16(d.afe_err_u16), u8(d.afe_state), 0x00) +
        struct.pack('<3H', *[u16(t + 40) for t in d.cell_temps_c]) +
        struct.pack('<h', i16(d.board_temp_c)) +
        b''.join(struct.pack('<H', u16(v)) for v in d.cell_volts_mv) +
        struct.pack('<hBBB', i16(d.cadc_curr), 0x00, 0x00, 0x00)
    )
    return write_regs + read_regs


# ==============================================================================
# 0x41 / 0x45
# ==============================================================================


def pack_chg_pwr_ack(obj: int, pwr: int) -> bytes:
    return bytes([u8(obj)]) + struct.pack('<H', u16(pwr))


def pack_cali_ack(result: int) -> bytes:
    return bytes([0x00]) + struct.pack('<H', u16(result))


# ==============================================================================
# 0xB1 测试参数（27B，boardADC_EN=1 扩展分支）
# ==============================================================================


def pack_test_param(d, v2_curr_order: bool = False) -> bytes:
    """27B：V3 偏移 24~25 为充流、26~27 为放流；V2 两者顺序相反"""
    chg_i = max(0, d.bat_curr)
    dsg_i = max(0, -d.bat_curr)
    first_i, second_i = (dsg_i, chg_i) if v2_curr_order else (chg_i, dsg_i)
    return struct.pack(
        '<hhHHHHIB' + 'Hhhhh',
        i16(d.bat_temp_min), i16(d.bat_temp_max), u16(d.cell_min_mv), u16(d.cell_max_mv),
        u16(d.init_finish), u16(d.sys_err_code), u32(d.bms_ext_err_u32),
        u8(0 if d.dsg_mos_state == InOutState.WORK else 1),
        u16(d.bat_volt // 10), i16(d.bat_temp_max), i16(d.mos_temp_c),
        i16(first_i), i16(second_i),
    )


# ==============================================================================
# 0xD1 / 0xD3 四字节控制应答
# ==============================================================================


def pack_ctl_ack(op: int, result: int, info: int) -> bytes:
    return struct.pack('<BbH', u8(op), max(-128, min(127, result)), u16(info))


# ==============================================================================
# 0xD7 均衡调试
# ==============================================================================


def pack_bal_status(snap: dict) -> bytes:
    return struct.pack(
        '<BBBBBBBB' + 'H' * 9 + 'hhhh' + 'HH',
        u8(snap['sub']), 0, u8(snap['proto']), u8(snap['ctrl_mode']),
        u8(snap['algo_mode']), u8(snap['flags']), u8(snap['active_count']),
        u8(snap['stop_reason']),
        u16(snap['block_mask']), u16(snap['target_mask']), u16(snap['hw_mask']),
        u16(snap['manual_mask']), u16(snap['rest_timer']), u16(snap['rest_target']),
        u16(snap['manual_remain']), u16(snap['cell_max_mv']), u16(snap['cell_min_mv']),
        i16(snap['board_temp']), i16(snap['cell_temp_max']), i16(snap['cell_temp_min']),
        i16(snap['pack_curr']),
        u16(snap['candidate_mask']), u16(0),
    ) + b''.join(struct.pack('<H', u16(v)) for v in snap['cells']) \
      + b''.join(struct.pack('<h', i16(v)) for v in snap['delta_q'])


def pack_bal_ctrl_ack(sub: int, result: int, mode: int, stop: int, mask: int) -> bytes:
    return struct.pack('<BbBBH', u8(sub), max(-128, min(127, result)),
                       u8(mode), u8(stop), u16(mask))


def pack_bal_error(sub: int, result: int) -> bytes:
    return struct.pack('<Bb', u8(sub), max(-128, min(127, result)))


# ==============================================================================
# 0xD8 SOX 遥测外层封装
# ==============================================================================


def pack_sox_frame(uc_type: int, flags: int, seq: int, tick_ms: int,
                   step: int, data: bytes) -> bytes:
    """InnerHeader(14B) + Data + CRC16-MODBUS(2B)"""
    from .common import calc_crc16_modbus
    inner = struct.pack('<BBBBHII', 1, u8(uc_type), u8(flags), 0,
                        u16(seq), u32(tick_ms), u32(step)) + data
    return inner + struct.pack('<H', calc_crc16_modbus(inner))
