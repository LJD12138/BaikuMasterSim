# -*- coding: utf-8 -*-
"""
common.py - 百酷协议公共定义（对齐《00_公共定义 V1.1》）

集中存放帧层常量、设备地址、七套编号体系、通用枚举、位图与 CRC16-MODBUS。
各分册专属结构由 host_codec / bms_codec / mppt_codec 各自维护，此处不重复定义。
"""

import struct
from typing import List

# ==============================================================================
# 1 帧层常量（00_公共定义 §2.1）
# ==============================================================================
FRAME_HEADER = 0xAA
FRAME_PREFIX_LEN = 3          # HEADER + ADDR + LEN
FRAME_OVERHEAD_LEN = 3        # CMD + SN + CHECK
FRAME_MIN_LEN_VAL = 3         # PAYLOAD 为 0
FRAME_MAX_LEN_VAL = 252       # PAYLOAD 为 249
FRAME_PAYLOAD_MAX_LEN = 249
FRAME_TOTAL_MIN_LEN = 6
FRAME_TOTAL_MAX_LEN = 255

SN_DEFAULT = 0x00
SN_UPGRADE_INIT = 1

# ==============================================================================
# 2 设备地址 DevAddr_E（00_公共定义 §2.2）
# ==============================================================================
ADDR_BMS = 0x10
ADDR_HOST = 0x20
ADDR_MPPT = 0x30
ADDR_DCAC = 0x40
ADDR_CONSOLE = 0xEF
ADDR_BMS_V1_SLAVE = 0xEE      # BMS V1 从机外部链路
ADDR_BMS_V1_INTERNAL = 0x01   # BMS V1 内部链路（bmsDEV_ADRR）
ADDR_BMS_V2_SLAVE = 0x11      # BMS V2 从机外部链路

# Console 的 ExtractCompleteFrames() 仅识别以下地址
CONSOLE_ACCEPTED_ADDRS = frozenset((ADDR_CONSOLE, ADDR_BMS_V1_SLAVE, ADDR_BMS_V1_INTERNAL))

# ==============================================================================
# 3 业务魔数与密钥（00_公共定义 §2.4）
# ==============================================================================
KEY_LOG_OP = 0x5A
LOG_READ_ALL = 0xFFFF
LOG_TYPE_PERIODIC = 0x5A
LOG_TYPE_FAULT = 0xA5
PARA_RECORD_VALID = 0xAA
APP_INIT_FINISH_MAGIC = 0xAAAA
MEM_PARAM_DATA_MAX_LEN = 246
UPGRADE_DATA_MAX_LEN = 249
SOX_DBG_CALIB_MAGIC_HPPC = 0x48505043
BMS_BAL_DBG_MAGIC = 0x42414C44

# ==============================================================================
# 4 通用枚举
# ==============================================================================


class DevState:
    """DevState_E（V2/V3 顺序）。Host V1 的 7/8 相反，见 HOST_V1_DEV_STATE_OTA。"""
    LOST = 0
    INIT = 1
    CLOSING = 2
    SHUT_DOWN = 3
    ERR = 4
    BOOTING = 5
    WORK = 6
    OTA = 7
    ENG = 8


# Host V1：7=工程模式，8=升级模式（反直觉，见方案 §4.2 #4）
HOST_V1_DEV_STATE_ENG = 7
HOST_V1_DEV_STATE_OTA = 8


def host_v1_state(state: int) -> int:
    """把内部 DevState_E 映射为 Host V1 的 7/8 反转编码"""
    if state == DevState.OTA:
        return HOST_V1_DEV_STATE_OTA
    if state == DevState.ENG:
        return HOST_V1_DEV_STATE_ENG
    return state


class InOutState:
    """InOutState_E"""
    CLOSING = 0
    OFF = 1
    PROTECT = 2
    ERR = 3
    STARTING = 4
    WORK = 5


class SwitchObject:
    """SwitchObject_E"""
    SYSTEM = 0x00
    USB = 0x01
    LIGHT = 0x02
    DCAC = 0x03
    DC = 0x04
    DCAC_CHG = 0x05
    MPPT_CHG = 0x06
    BUZZER = 0x07
    LIMIT_CURR = 0x08
    THERMAL = 0x09
    CHG_MOS = 0x0A
    DSG_MOS = 0x0B


class BmsWorkState:
    NULL = 0
    DISCHG = 1
    CHG = 2


class BatState:
    NULL = 0
    DISCHG_IDLE = 1
    DISCHG_READY_IDLE = 2
    NORMAL = 3
    CHG_READY_FULL = 4
    CHG_FULL = 5


class ParaWorkState:
    NULL = 0
    OFF = 1
    SLAVE = 2
    MASTER_READY = 3
    MASTER = 4


class ParaMode:
    DISCHG = 0
    MASTER_100 = 1
    SLAVE_0 = 2
    WAIT_ENTER_CHG = 3
    CHG = 4


class SysSetCmd:
    """SysSetCmd_E"""
    INIT_BOOT_PARAM = 0x00000000
    INIT_FINISH = 0x88888888
    NEED_UPGRADE = 0xAAAAAAAA
    DISPLAY_MODE = 0xAAAABBBB
    LOW_POWER = 0xBBBBCCCC
    INIT_APP_PARAM = 0xEFEFFEFE


class MemParamErr:
    """MemParamErr_E（int8）"""
    OK = 1
    NULL_PTR = -1
    MODULE_UNSUPPORTED = -2
    NOT_DEFINED = -3
    LEN_MISMATCH = -4
    PERSIST_FAIL = -5
    VALIDATE_FAIL = -6
    BAD_PAYLOAD_LEN = -10


class MemModule:
    CURRENT = 0x00
    HOST = 0x01
    BMS = 0x02
    MPPT = 0x03
    DCAC = 0x04
    MEGMEET_AC = 0x05
    MEGMEET_DC = 0x06


class SysSetResult:
    OK = 0x00
    FAIL = 0xFF


class PrintTarget:
    APP = 0x00
    BOOT = 0x01


class CommonOpResult:
    OK = 0x00


class CaliObj:
    CURRENT = 0x00
    TIME = 0x01
    ALL = 0xFF


class ChgPwrObj:
    MPPT = 0x00
    DCAC = 0x01


class UpgradeProto:
    NONE = 0x00
    XMODEM = 0x01
    BAIKU = 0x02


class MpptWorkMode:
    NONE = 0
    PV = 1
    ADAPTER = 2


class HealthSubCmd:
    CAP = 0x00
    SUMMARY = 0x01
    TASKS = 0x02
    QUEUES = 0x03
    RESET_LATCH = 0x04


class HealthAlarmBit:
    """0xD5 摘要 usAlarmActiveMask"""
    STACK_WARN = 1 << 0
    STACK_CRIT = 1 << 1
    HEAP_WARN = 1 << 2
    HEAP_CRIT = 1 << 3
    CPU_HIGH = 1 << 4
    QUEUE_FULL = 1 << 5
    QUEUE_CORRUPT = 1 << 6
    STACK_WASTE = 1 << 7
    HEAP_WASTE = 1 << 8


# 0x08 请求参数类型（ParamGetType_E）
PARAM_GET_SINGLE_BMS = 0x10
PARAM_GET_PARA_BMS = 0x11
PARAM_GET_OLD_PARA_BMS = 0x01


class MemObject:
    SYS = 0x00
    BMS = 0x01
    DCAC = 0x02
    MPPT = 0x03
    USB = 0x04
    DISPLAY = 0x05
    AFE = 0x06
    SOX = 0x07
    PARA = 0x08


class LogUnlockResult:
    UNLOCKED = 0x00
    LOCKED = 0x01
    BAD_KEY = 0xFE


class LogSlotResult:
    EMPTY = 0x00
    OK = 0x01
    CRC_ERR = 0x02
    FAIL = 0x03


class LogResetResult:
    OK = 0x00
    RESETTING = 0x01
    EEPROM_FAIL = 0x02
    NOT_READY = 0x03


# 状态查询偏移体系（0x03 请求偏移 0x00~0x09，与开关对象编号独立）
STATE_QUERY_ORDER = ("system", "usb", "light", "dcac", "dc", "dcac_chg", "mppt_chg", "buzzer", "limit_curr", "thermal")


# ==============================================================================
# 5 数值钳位（入口校验后内部流转不再重复校验，仅防 struct 越界）
# ==============================================================================


def _clamp(val, lo, hi) -> int:
    try:
        v = int(val)
    except (TypeError, ValueError):
        return 0
    return lo if v < lo else (hi if v > hi else v)


def u8(v) -> int:
    return _clamp(v, 0, 0xFF)


def i8(v) -> int:
    return _clamp(v, -0x80, 0x7F)


def u16(v) -> int:
    return _clamp(v, 0, 0xFFFF)


def i16(v) -> int:
    return _clamp(v, -0x8000, 0x7FFF)


def u32(v) -> int:
    return _clamp(v, 0, 0xFFFFFFFF)


def i32(v) -> int:
    return _clamp(v, -0x80000000, 0x7FFFFFFF)


def u64(v) -> int:
    return _clamp(v, 0, 0xFFFFFFFFFFFFFFFF)


# ==============================================================================
# 6 校验算法
# ==============================================================================


def calc_checksum(data: bytes) -> int:
    """8 位累加和取反加一，覆盖 CMD..PAYLOAD"""
    return ((~sum(data)) + 1) & 0xFF


def calc_crc16_modbus(data: bytes) -> int:
    """CRC16-MODBUS：初值 0xFFFF，多项式 0xA001（反射），输出小端"""
    crc = 0xFFFF
    for b in data:
        crc ^= b
        for _ in range(8):
            if crc & 0x0001:
                crc = (crc >> 1) ^ 0xA001
            else:
                crc >>= 1
    return crc & 0xFFFF


# ==============================================================================
# 7 公共结构打包
# ==============================================================================


def pack_task_debug(task_id: int = 2, step: int = 0, in_param: int = 0,
                    step_wait: int = 0, step_rep: int = 0, task_wait: int = 0) -> bytes:
    """TaskDebug_T（10B）：ID(1) Step(1) InParam(2) StepWait(2) StepRep(2) TaskWait(2)"""
    return struct.pack('<BBHHHH', u8(task_id), u8(step), u16(in_param),
                       u16(step_wait), u16(step_rep), u16(task_wait))


def pack_char_array(text: str, length: int) -> bytes:
    """定长 ASCII 字符串，不足补 0，超长截断"""
    raw = text.encode('ascii', errors='ignore')[:length]
    return raw + b'\x00' * (length - len(raw))


def pack_version_string(sw_ver: str, hw_ver: str) -> bytes:
    """版本串格式：软件版本\\0\\r\\n\\0硬件版本\\0\\r\\n\\0"""
    return sw_ver.encode('ascii', errors='ignore') + b'\x00\r\n\x00' + \
        hw_ver.encode('ascii', errors='ignore') + b'\x00\r\n\x00'


def pack_version_string_fixed(sw_ver: str, hw_ver: str, sw_len: int, hw_len: int) -> bytes:
    """定长版本串：char[sw_len] + 0D0A00 + char[hw_len] + 0D0A00"""
    return pack_char_array(sw_ver, sw_len) + b'\r\n\x00' + \
        pack_char_array(hw_ver, hw_len) + b'\r\n\x00'


def pack_state_t(chg_perm: bool, dischg_perm: bool, log_lock: bool, sys_state: int) -> int:
    """
    主机系统状态位域 State_T（16 位）。
    bit1 bImpermDisChg 为反逻辑：0=许可放电、1=禁止放电。
    """
    v = 0
    if chg_perm:
        v |= 0x0001
    if not dischg_perm:
        v |= 0x0002
    if log_lock:
        v |= 0x0004
    v |= (u8(sys_state) & 0x07) << 8
    return v


def errcode_u_from_bms_err(bms_err: int) -> int:
    """
    BmsErrCode_N(32) -> ErrCode_U(32) 的近似映射（位序完全不同，必须独立函数）。
    仅映射语义相同的保护位，其余丢弃。
    """
    table = {
        0: 0,    # 充电过压 -> 单体过压
        1: 1,    # 放电欠压 -> 单体欠压
        8: 5,    # 充电低温 -> 充电低温
        9: 4,    # 充电高温 -> 充电过温
        10: 7,   # 放电低温 -> 放电低温
        11: 6,   # 放电高温 -> 放电过温
        12: 12,  # AFE 丢失 -> AFE 丢失
        17: 0,   # 单体过压 -> 单体过压
        16: 1,   # 单体低压 -> 单体欠压
        18: 8,   # 充电过流 -> 充电过流
        19: 9,   # 放电过流 -> 放电过流
        27: 31,  # 断线 -> 平衡线丢失
        28: 15,  # 低电压过载 -> 低电压过载报警
    }
    out = 0
    for src, dst in table.items():
        if bms_err & (1 << src):
            out |= 1 << dst
    return out


def bms_err_from_errcode_u(err: int) -> int:
    """ErrCode_U(32) -> BmsErrCode_N(32)，与 errcode_u_from_bms_err 互逆的近似映射"""
    out = 0
    for src, dst in {0: 17, 1: 16, 2: 25, 3: 24, 4: 21, 5: 20, 6: 23, 7: 22,
                     8: 18, 9: 19, 10: 5, 12: 12, 15: 28, 31: 27}.items():
        if err & (1 << src):
            out |= 1 << dst
    return out


def split_frames(payload: bytes, chunk: int) -> List[bytes]:
    """按固定长度切分载荷（OTA 快照分片、日志批量下发复用）"""
    return [payload[i:i + chunk] for i in range(0, len(payload), chunk)]
