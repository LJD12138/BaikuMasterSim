# -*- coding: utf-8 -*-
"""
models.py - 百酷通信协议指令定义与数据载荷结构 (严格对齐《百酷上位机通讯协议规范 V2.0-APP》)

所有多字节数据均采用 Little-Endian (小端模式, 低字节在前)
"""

import struct

# ==============================================================================
# 指令功能码定义
# ==============================================================================
CMD_CTRL_SWITCH_REQ       = 0x01  # 开关控制请求
CMD_CTRL_SWITCH_ACK       = 0x02  # 开关控制应答 (2B)
CMD_GET_OVERVIEW_REQ      = 0x07  # 获取运行概览请求
CMD_GET_OVERVIEW_ACK      = 0x08  # 获取运行概览应答 (14B)
CMD_GET_BMS_REQ           = 0x09  # 获取 BMS 遥测参数请求
CMD_GET_BMS_ACK           = 0x0A  # 获取 BMS 遥测参数应答 (65B)
CMD_GET_DCAC_REQ          = 0x0B  # 获取 DCAC 逆变参数请求
CMD_GET_DCAC_ACK          = 0x0C  # 获取 DCAC 逆变参数应答 (67B)
CMD_GET_MPPT_REQ          = 0x0D  # 获取 MPPT 光伏参数请求
CMD_GET_MPPT_ACK          = 0x0E  # 获取 MPPT 光伏参数应答 (44B)
CMD_GET_USB_REQ           = 0x0F  # 获取 USB 详细参数请求
CMD_GET_USB_ACK           = 0x10  # 获取 USB 详细参数应答 (18B)
CMD_GET_DC_REQ            = 0x11  # 获取 DC 12V 详细参数请求
CMD_GET_DC_ACK            = 0x12  # 获取 DC 12V 详细参数应答 (18B)
CMD_GET_SYS_REQ           = 0x13  # 获取 System 系统详细参数请求
CMD_GET_SYS_ACK           = 0x14  # 获取 System 系统详细参数应答 (41B)

CMD_SET_CHG_PWR_REQ       = 0x40  # 设置最大充电功率请求
CMD_SET_CHG_PWR_ACK       = 0x41  # 设置最大充电功率应答 (3B)
CMD_SET_CALI_REQ          = 0x44  # 电流校准请求
CMD_SET_CALI_ACK          = 0x45  # 电流校准应答 (2B)

CMD_GET_MEM_REQ           = 0x80  # 读取记忆参数/版本号请求 (3B)
CMD_GET_MEM_ACK           = 0x81  # 读取记忆参数应答 (变长: 3B头 + 字符串)
CMD_WRITE_MEM_REQ         = 0x82  # 写入记忆参数请求 (变长)
CMD_WRITE_MEM_ACK         = 0x83  # 写入记忆参数应答 (1B: 0=成功)
CMD_SET_PRINT_REQ         = 0x84  # 设置调试打印掩码请求 (5B: 1B区域 + 4B掩码)
CMD_SET_PRINT_ACK         = 0x85  # 设置调试打印掩码应答 (1B: 0=成功)
CMD_GET_PRINT_REQ         = 0x86  # 获取调试打印掩码请求 (1B: 区域)
CMD_GET_PRINT_ACK         = 0x87  # 获取调试打印掩码应答 (5B: 1B区域 + 4B掩码)
CMD_SYS_SET_REQ           = 0x88  # 系统设置与工作模式请求 (OTA 触发等, 5B)
CMD_SYS_SET_ACK           = 0x89  # 系统设置与工作模式应答 (1B: 0=成功)

CMD_SET_OTA_PROTO_REQ     = 0xC2  # 固件升级协议与总包数协商请求 (3B)
CMD_SET_OTA_PROTO_ACK     = 0xC3  # 固件升级协议与总包数协商应答 (3B)
CMD_OTA_NAK_START         = 0xC4  # 请求开始发送/重发当前包 (NAK, 0B)
CMD_OTA_DATA              = 0xC5  # 推送固件二进制分片数据包 (变长, SN=包号)
CMD_OTA_ACK_NEXT          = 0xC6  # 确认当前包成功并请求下一包 (ACK, 0B)
CMD_OTA_EOT               = 0xC7  # 固件传输完成 (EOT, 0B)
CMD_OTA_CANCEL            = 0xC8  # 固件升级取消/中止 (CAN, 0B)

# 设备工作状态 (DevState_E)
DEV_STATE_LOST            = 0x00  # 丢失/离线
DEV_STATE_INIT            = 0x01  # 初始化
DEV_STATE_CLOSING         = 0x02  # 关闭中
DEV_STATE_SHUTDOWN        = 0x03  # 关机
DEV_STATE_FAULT           = 0x04  # 故障
DEV_STATE_BOOTING         = 0x05  # 装载中
DEV_STATE_WORK            = 0x06  # 工作中 (正常)
DEV_STATE_OTA             = 0x07  # OTA 升级模式
DEV_STATE_ENG             = 0x08  # 工程模式

# 开关控制对象 (SwitchObject_E)
SW_OBJ_SYSTEM             = 0x00  # 系统总开关
SW_OBJ_USB                = 0x01  # USB 模块
SW_OBJ_LED                = 0x02  # LED 应急照明
SW_OBJ_DCAC_DISCHG        = 0x03  # DCAC 交流逆变输出
SW_OBJ_DC12V              = 0x04  # DC 12V 输出
SW_OBJ_DCAC_CHG           = 0x05  # DCAC 交流充电输入

# 开关动作 (SwitchAction_E)
SW_ACT_OFF                = 0x00  # 关
SW_ACT_ON                 = 0x01  # 开
SW_ACT_TOGGLE             = 0xFF  # 翻转取反

# ==============================================================================
# 数值安全钳位辅助函数 (防越界 crash struct.pack)
# ==============================================================================

def clamp_u8(val) -> int:
    try:
        return max(0, min(255, int(val or 0)))
    except Exception:
        return 0

def clamp_i8(val) -> int:
    try:
        return max(-128, min(127, int(val or 0)))
    except Exception:
        return 0

def clamp_u16(val) -> int:
    try:
        return max(0, min(65535, int(val or 0)))
    except Exception:
        return 0

def clamp_i16(val) -> int:
    try:
        return max(-32768, min(32767, int(val or 0)))
    except Exception:
        return 0

def clamp_u32(val) -> int:
    try:
        return max(0, min(0xFFFFFFFF, int(val or 0)))
    except Exception:
        return 0

def clamp_i32(val) -> int:
    try:
        return max(-2147483648, min(2147483647, int(val or 0)))
    except Exception:
        return 0

def clamp_u64(val) -> int:
    try:
        return max(0, min(0xFFFFFFFFFFFFFFFF, int(val or 0)))
    except Exception:
        return 0

# ==============================================================================
# 数据打包函数
# ==============================================================================

def pack_overview_payload(
    sys_state: int, bat_volt: int, bat_curr: int,
    chg_perm: int, dsg_perm: int, usb_state: int, led_state: int,
    dcac_dis_state: int, dc_state: int, dcac_chg_state: int, mppt_state: int,
    soc: int
) -> bytes:
    """
    组装 0x08 运行概览 Payload (严格 14 字节)
    B(0:主状态) + H(1~2:电压 0.01V) + h(3~4:电流 0.01A) +
    B(5:充许可) + B(6:放许可) + B(7:USB) + B(8:LED) +
    B(9:DCAC放) + B(10:DC) + B(11:DCAC充) + B(12:MPPT) + B(13:SOC %)
    """
    return struct.pack(
        '<BHhBBBBBBBBB',
        clamp_u8(sys_state),
        clamp_u16(bat_volt),
        clamp_i16(bat_curr),
        clamp_u8(chg_perm),
        clamp_u8(dsg_perm),
        clamp_u8(usb_state),
        clamp_u8(led_state),
        clamp_u8(dcac_dis_state),
        clamp_u8(dc_state),
        clamp_u8(dcac_chg_state),
        clamp_u8(mppt_state),
        clamp_u8(soc)
    )

def pack_bms_payload(
    dev_state: int, err_code_u64: int, work_state: int, perm: int,
    auto_off_cnt: int, auto_off_time: int, max_temp: int, min_temp: int,
    total_soc: int, total_curr: int, chg_full_min: int, dsg_empty_min: int,
    max_chg_pwr: int, max_dsg_pwr: int, online_num: int, master_num: int,
    state_u16: int, host_soc: int, host_volt: int, host_curr: int,
    host_calc_cap: int, cycle_cnt: int, host_tmax: int, host_tmin: int,
    board_tmax: int, host_err_u32: int,
    task_id: int = 2, task_step: int = 0
) -> bytes:
    """
    组装 0x0A BMS 遥测 Payload (严格 65 字节)
    映射 Bms_T (19B) + BmsRx_T (36B) + 任务缓存 (10B)
    """
    # 1. Bms_T (19B): B(0) + Q(1~8 err) + B(9 work) + B(10 perm) + H(11~12 cnt) + H(13~14 time) + h(15~16 tmax) + h(17~18 tmin)
    bms_t = struct.pack(
        '<BQBBHHhh',
        clamp_u8(dev_state),
        clamp_u64(err_code_u64),
        clamp_u8(work_state),
        clamp_u8(perm),
        clamp_u16(auto_off_cnt),
        clamp_u16(auto_off_time),
        clamp_i16(max_temp),
        clamp_i16(min_temp)
    )
    # 2. BmsRx_T (36B): H(soc) + h(curr) + H(chg_full) + H(dsg_empty) + H(max_chg) + H(max_dsg) + BB(num) + H(state) + H(h_soc) + H(h_volt) + h(h_curr) + H(cap) + H(cycle) + hhh(tmax,tmin,board) + I(err32)
    bms_rx = struct.pack(
        '<HhHHHHBBHHHhHHhhhI',
        clamp_u16(total_soc),
        clamp_i16(total_curr),
        clamp_u16(chg_full_min),
        clamp_u16(dsg_empty_min),
        clamp_u16(max_chg_pwr),
        clamp_u16(max_dsg_pwr),
        clamp_u8(online_num),
        clamp_u8(master_num),
        clamp_u16(state_u16),
        clamp_u16(host_soc),
        clamp_u16(host_volt),
        clamp_i16(host_curr),
        clamp_u16(host_calc_cap),
        clamp_u16(cycle_cnt),
        clamp_i16(host_tmax),
        clamp_i16(host_tmin),
        clamp_i16(board_tmax),
        clamp_u32(host_err_u32)
    )
    # 3. 任务运行缓存 (10B): BBHHHH
    task_cache = struct.pack(
        '<BBHHHH',
        clamp_u8(task_id),
        clamp_u8(task_step),
        0, 0, 0, 0
    )

    return bms_t + bms_rx + task_cache

def pack_dcac_payload(
    dev_state: int, err_code_u32: int, chg_state: int, dischg_state: int,
    para_state: int, perm: int, auto_off_cnt: int, auto_off_time: int, max_temp: int,
    in_volt: int, in_curr: int, in_pwr: int, in_chg_pwr: int, in_freq: int,
    out_volt: int, out_curr: int, out_pwr: int, out_freq: int,
    para_in_max_pwr: int, para_in_pwr: int, para_in_mode: int, chg_pwr: int, max_in_pwr: int,
    temp_max: int, temp_min: int, u_state: int,
    err_dc: int, err_ac: int, err_grid: int, err_sys: int,
    task_id: int = 2, task_step: int = 0
) -> bytes:
    """
    组装 0x0C DCAC 逆变 Payload (严格 67 字节)
    映射 Dcac_T (15B) + DcacRx_T (42B) + 任务缓存 (10B)
    """
    # 1. Dcac_T (15B): B(0) + I(1~4 err) + BBBB(5~8) + HH(9~12) + h(13~14)
    dcac_t = struct.pack(
        '<BIBBBBHHh',
        clamp_u8(dev_state),
        clamp_u32(err_code_u32),
        clamp_u8(chg_state),
        clamp_u8(dischg_state),
        clamp_u8(para_state),
        clamp_u8(perm),
        clamp_u16(auto_off_cnt),
        clamp_u16(auto_off_time),
        clamp_i16(max_temp)
    )
    # 2. DcacRx_T (42B): 13路H(26B) + 1路h(chg_pwr) + 1路H(max_in) + 2路h(temp) + 4路H(errs: dc/ac/grid/sys) = 21个2B = 42B
    dcac_rx = struct.pack(
        '<HHHHHHHHHHHHHhHhhHHHH',
        clamp_u16(in_volt),
        clamp_u16(in_curr),
        clamp_u16(in_pwr),
        clamp_u16(in_chg_pwr),
        clamp_u16(in_freq),
        clamp_u16(out_volt),
        clamp_u16(out_curr),
        clamp_u16(out_pwr),
        clamp_u16(out_freq),
        clamp_u16(para_in_max_pwr),
        clamp_u16(para_in_pwr),
        clamp_u16(para_in_mode),
        clamp_i16(chg_pwr),
        clamp_u16(max_in_pwr),
        clamp_i16(temp_max),
        clamp_i16(temp_min),
        clamp_u16(u_state),
        clamp_u16(err_dc),
        clamp_u16(err_ac),
        clamp_u16(err_grid),
        clamp_u16(err_sys)
    )
    # 3. 任务缓存 (10B): BBHHHH
    task_cache = struct.pack(
        '<BBHHHH',
        clamp_u8(task_id),
        clamp_u8(task_step),
        0, 0, 0, 0
    )

    return dcac_t + dcac_rx + task_cache

def pack_mppt_payload(
    dev_state: int, work_mode: int, err_code_u32: int, auto_off_time: int,
    auto_off_cnt: int, in_pwr: int, chg_perm: int, max_temp: int,
    in_type: int, rec_err: int, in_volt: int, in_curr: int, in_pwr_rx: int,
    out_volt: int, out_curr: int, out_pwr_rx: int, max_in_pwr: int, rec_max_temp: int,
    task_id: int = 2, task_step: int = 0
) -> bytes:
    """
    组装 0x0E MPPT 光伏 Payload (严格 44 字节)
    映射 Mppt_T (15B) + MpptRx_T (19B) + 任务缓存 (10B)
    """
    # 1. Mppt_T (15B): BB(0~1) + I(2~5) + H(6~7) + H(8~9) + H(10~11) + B(12) + h(13~14)
    mppt_t = struct.pack(
        '<BBIHHHBh',
        clamp_u8(dev_state),
        clamp_u8(work_mode),
        clamp_u32(err_code_u32),
        clamp_u16(auto_off_time),
        clamp_u16(auto_off_cnt),
        clamp_u16(in_pwr),
        clamp_u8(chg_perm),
        clamp_i16(max_temp)
    )
    # 2. MpptRx_T (19B): B(15 in_type) + H(16~17 err) + 7路H(in/out V/I/P/max) + h(rec_tmax)
    mppt_rx = struct.pack(
        '<BHHHHHHHHh',
        clamp_u8(in_type),
        clamp_u16(rec_err),
        clamp_u16(in_volt),
        clamp_u16(in_curr),
        clamp_u16(in_pwr_rx),
        clamp_u16(out_volt),
        clamp_u16(out_curr),
        clamp_u16(out_pwr_rx),
        clamp_u16(max_in_pwr),
        clamp_i16(rec_max_temp)
    )
    # 3. 任务缓存 (10B): BBHHHH
    task_cache = struct.pack(
        '<BBHHHH',
        clamp_u8(task_id),
        clamp_u8(task_step),
        0, 0, 0, 0
    )

    return mppt_t + mppt_rx + task_cache

def pack_usb_payload(
    dev_state: int, err_bit: int, auto_off_time: int, auto_off_cnt: int,
    in_volt: int, in_curr: int, out_pwr: int, wc_pwr: int, pd_pwr: int, max_temp: int
) -> bytes:
    """
    组装 0x10 USB 模块 Payload (严格 18 字节)
    BB(0~1) + HHHHHHH(2~15) + h(16~17)
    """
    return struct.pack(
        '<BBHHHHHHHh',
        clamp_u8(dev_state),
        clamp_u8(err_bit),
        clamp_u16(auto_off_time),
        clamp_u16(auto_off_cnt),
        clamp_u16(in_volt),
        clamp_u16(in_curr),
        clamp_u16(out_pwr),
        clamp_u16(wc_pwr),
        clamp_u16(pd_pwr),
        clamp_i16(max_temp)
    )

def pack_dc_payload(
    dev_state: int, err_bit: int, in_volt: int, in_curr: int,
    out_volt: int, out_curr: int, out_pwr: int, auto_off_time: int,
    auto_off_cnt: int, max_temp: int
) -> bytes:
    """
    组装 0x12 DC 12V 模块 Payload (严格 18 字节)
    BB(0~1) + HHHHHHH(2~15) + h(16~17)
    """
    return struct.pack(
        '<BBHHHHHHHh',
        clamp_u8(dev_state),
        clamp_u8(err_bit),
        clamp_u16(in_volt),
        clamp_u16(in_curr),
        clamp_u16(out_volt),
        clamp_u16(out_curr),
        clamp_u16(out_pwr),
        clamp_u16(auto_off_time),
        clamp_u16(auto_off_cnt),
        clamp_i16(max_temp)
    )

def pack_system_payload(
    dev_state: int, err_code: int, perm: int, init_flag: int, power_type: int,
    mppt_set_pwr: int, dcac_set_pwr: int, auto_off_cnt: int, auto_off_time: int,
    sleep_cnt: int, max_temp: int, min_temp: int, board_temp: int,
    volt_max: int, volt_min: int, out_pwr: int, in_pwr: int,
    task_id: int = 1, task_step: int = 0
) -> bytes:
    """
    组装 0x14 System 系统 Payload (严格 41 字节)
    映射 SysInfo_T (31B) + 任务缓存 (10B)
    """
    # 1. SysInfo_T (31B): B(0) + H(1~2 err) + B(3 perm) + H(4~5 init) + B(6 pwr_type) + 5路H(7~16) + 3路h(17~22 temp) + 4路H(23~30)
    sys_info = struct.pack(
        '<BHBHB HHHHH hhh HHHH',
        clamp_u8(dev_state),
        clamp_u16(err_code),
        clamp_u8(perm),
        clamp_u16(init_flag),
        clamp_u8(power_type),
        clamp_u16(mppt_set_pwr),
        clamp_u16(dcac_set_pwr),
        clamp_u16(auto_off_cnt),
        clamp_u16(auto_off_time),
        clamp_u16(sleep_cnt),
        clamp_i16(max_temp),
        clamp_i16(min_temp),
        clamp_i16(board_temp),
        clamp_u16(volt_max),
        clamp_u16(volt_min),
        clamp_u16(out_pwr),
        clamp_u16(in_pwr)
    )
    # 2. 任务缓存 (10B): BBHHHH
    task_cache = struct.pack(
        '<BBHHHH',
        clamp_u8(task_id),
        clamp_u8(task_step),
        0, 0, 0, 0
    )

    return sys_info + task_cache

def pack_switch_ack(obj: int, state: int) -> bytes:
    """组装 0x02 开关执行应答 (2 字节)"""
    return bytes([clamp_u8(obj), clamp_u8(state)])

def pack_set_pwr_ack(obj: int, pwr: int) -> bytes:
    """组装 0x41 功率设定应答 (3 字节: 1B 对象 + 2B 设定功率)"""
    return bytes([clamp_u8(obj)]) + struct.pack('<H', clamp_u16(pwr))

def pack_cali_ack(result: int = 2) -> bytes:
    """组装 0x45 电流校准应答 (2 字节 uint16: 2=校准成功)"""
    return struct.pack('<H', clamp_u16(result))

def pack_mem_ack(mo: int, data_str: str, category: int = 0, subitem: int = 1) -> bytes:
    """
    组装 0x81 记忆参数/版本号应答 (严格对齐协议 4.11 节与固件解析)
    MO(1B) + 参数大类(1B) + 参数子项(1B) + 字符串
    """
    header = bytes([clamp_u8(mo), clamp_u8(category), clamp_u8(subitem)])
    return header + data_str.encode('ascii', errors='ignore')

def pack_write_mem_ack(result: int = 0) -> bytes:
    """组装 0x83 写入记忆参数应答 (1 字节: 0x00=成功, 0xFF=失败)"""
    return bytes([clamp_u8(result)])

def pack_set_print_ack(result: int = 0) -> bytes:
    """组装 0x85 设置 Print 状态应答 (1 字节: 0x00=成功, 0xFF=失败)"""
    return bytes([clamp_u8(result)])

def pack_get_print_ack(area: int = 0, mask: int = 0x0001FFFF) -> bytes:
    """组装 0x87 获取 Print 状态应答 (5 字节: 1B 区域 + 4B 掩码 uint32)"""
    return bytes([clamp_u8(area)]) + struct.pack('<I', clamp_u32(mask))

def pack_sys_set_ack(result: int = 0) -> bytes:
    """组装 0x89 系统设置应答 (严格按协议 4.15 节与固件: 1 字节执行结果 0=成功)"""
    return bytes([clamp_u8(result)])

def pack_ota_proto_ack(proto_type: int = 0x02, total_packs: int = 0) -> bytes:
    """组装 0xC3 设置升级协议应答 (3 字节: 1B 协议类型 + 2B 总包数)"""
    return bytes([clamp_u8(proto_type)]) + struct.pack('<H', clamp_u16(total_packs))

def pack_ota_flow_ack() -> bytes:
    """组装 0xC4/0xC6/0xC7/0xC8 无载荷流控报文 (0 字节)"""
    return b''
