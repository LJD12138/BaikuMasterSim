# -*- coding: utf-8 -*-
"""
device.py - 虚拟百酷主控设备状态与动态演化仿真模型
"""

import time
import math
import random
from dataclasses import dataclass, field
from ..protocol.models import (
    DEV_STATE_WORK, DEV_STATE_SHUTDOWN, DEV_STATE_FAULT, DEV_STATE_OTA,
    SW_OBJ_SYSTEM, SW_OBJ_USB, SW_OBJ_LED, SW_OBJ_DCAC_DISCHG,
    SW_OBJ_DC12V, SW_OBJ_DCAC_CHG, SW_ACT_OFF, SW_ACT_ON, SW_ACT_TOGGLE,
    clamp_i16, clamp_u16
)

@dataclass
class VirtualDeviceState:
    # 模块运行状态
    sys_state: int = DEV_STATE_WORK
    usb_state: int = DEV_STATE_WORK
    led_state: int = DEV_STATE_WORK
    dcac_dischg_state: int = DEV_STATE_WORK
    dc_state: int = DEV_STATE_WORK
    dcac_chg_state: int = DEV_STATE_WORK
    mppt_state: int = DEV_STATE_WORK

    # 电池核心参数
    bat_volt: int = 5120         # 51.20 V (单位: 0.01V)
    bat_curr: int = 1550         # 15.50 A 充电 (单位: 0.01A, 正为充, 负为放)
    soc: int = 85                # 85%
    soh: int = 100               # 100%
    chg_perm: int = 1            # 允许充电
    dsg_perm: int = 1            # 允许放电
    bat_temp_max: int = 28       # 28 ℃
    bat_temp_min: int = 24       # 24 ℃
    chg_full_min: int = 45       # 45 分钟充满
    dsg_empty_min: int = 0       # 0 分钟放空
    cycle_cnt: int = 38          # 循环 38 次

    # 设定功率挡位
    mppt_chg_pwr_set: int = 600  # 600 W
    dcac_chg_pwr_set: int = 1000 # 1000 W

    # 各支路实时功率
    pv_volt: int = 650           # 65.0 V (0.1V)
    pv_curr: int = 923           # 9.23 A (0.01A)
    pv_pwr: int = 5980           # 598.0 W (0.1W) -> 约 598 W
    
    ac_in_volt: int = 2200       # 220.0 V (0.1V)
    ac_in_curr: int = 45         # 4.5 A (0.1A)
    ac_in_pwr: int = 990         # 990 W
    ac_in_freq: int = 500        # 50.0 Hz (0.1Hz)

    ac_out_volt: int = 2200      # 220.0 V (0.1V)
    ac_out_curr: int = 28        # 2.8 A (0.1A)
    ac_out_pwr: int = 616        # 616 W
    ac_out_freq: int = 500       # 50.0 Hz

    usb_in_volt: int = 120       # 12.0 V (0.1V)
    usb_in_curr: int = 35        # 3.5 A (0.1A)
    usb_total_pwr: int = 42      # 42 W
    usb_wireless_pwr: int = 15   # 15 W
    usb_typec_pwr: int = 27      # 27 W
    usb_temp: int = 32           # 32 ℃

    dc_in_volt: int = 120        # 12.0 V (0.1V)
    dc_in_curr: int = 25         # 2.5 A (0.1A)
    dc_out_volt: int = 120       # 12.0 V (0.1V)
    dc_out_curr: int = 25        # 2.5 A (0.1A)
    dc_total_pwr: int = 30       # 30 W
    dc_temp: int = 30            # 30 ℃

    # 系统整机
    sys_temp_max: int = 36       # 36 ℃
    sys_temp_min: int = 22       # 22 ℃
    sys_temp_board: int = 29     # 29 ℃
    sys_bus_volt_max: int = 584  # 58.4 V (0.1V)
    sys_bus_volt_min: int = 432  # 43.2 V (0.1V)

    # 告警与错误字 (0为正常无告警)
    sys_err_code: int = 0        # 系统错误位图 (bit0~8: bOT, bUT, bOV, bUV, bOL, ...)
    bms_err_code_u64: int = 0    # BMS 综合错误码 (bit0~63)
    dcac_err_code_u32: int = 0   # DCAC 错误码 (bit0~31)
    mppt_err_code_u32: int = 0   # MPPT 错误码 (bit0~31)
    usb_err_bit: int = 0         # USB 错误位图 (bit0~7)
    dc_err_bit: int = 0          # DC 错误位图 (bit0~7)
    dcac_err_l: int = 0          # DCAC 错误字低位 (DC 侧)
    dcac_err_h: int = 0          # DCAC 错误字高位 (AC 侧)
    mppt_err_l: int = 0          # MPPT 错误字低位
    mppt_err_h: int = 0          # MPPT 错误字高位

    # 软硬件版本号
    main_sw_ver: str = "V2.1.0"
    main_hw_ver: str = "HW_1.0"
    bms_sw_ver: str = "V1.0.8"
    bms_hw_ver: str = "BMS_R2"

    # 调试打印掩码与记忆参数 (0x82~0x87)
    print_log_mask: int = 0x0001FFFF
    mem_params: bytearray = field(default_factory=lambda: bytearray(256))

    # OTA 固件升级流控状态 (0xC2~0xC8)
    ota_active: bool = False
    ota_target_obj: int = 0
    ota_total_packs: int = 0
    ota_received_packs: int = 0
    ota_received_bytes: int = 0

    # 动态演化控制开关
    auto_tick_enabled: bool = True
    last_tick_time: float = 0.0

    def __post_init__(self):
        self.last_tick_time = time.time()

    def tick(self):
        """周期时钟推进，执行动态参数演化与微小波动"""
        if not self.auto_tick_enabled:
            return

        now = time.time()
        dt = now - self.last_tick_time
        if dt < 0.5:
            return
        self.last_tick_time = now

        # 1. 模拟电压微小自然纹波 (±0.02V)
        volt_jitter = random.choice([-2, -1, 0, 1, 2])
        self.bat_volt = max(4200, min(5840, self.bat_volt + volt_jitter))

        # 2. 如果处于充电工作状态，功率在设定功率附近微波浮动
        if self.mppt_state == DEV_STATE_WORK and self.mppt_chg_pwr_set > 0:
            target_pwr = self.mppt_chg_pwr_set * 10
            pwr_jitter = random.randint(-15, 15)
            self.pv_pwr = max(0, target_pwr + pwr_jitter)
            self.pv_volt = 650 + random.randint(-5, 5)
            if self.pv_volt > 0:
                # pv_pwr: 0.1W, pv_volt: 0.1V, pv_curr: 0.01A
                # I(A) = P / U = (pv_pwr / 10) / (pv_volt / 10) = pv_pwr / pv_volt
                # I(0.01A) = I(A) * 100 = (pv_pwr * 100) / pv_volt
                self.pv_curr = clamp_u16(int((self.pv_pwr * 100) / self.pv_volt))
        else:
            self.pv_pwr = 0
            self.pv_curr = 0

        # 3. 计算整机总输入与总输出功率
        total_pin, total_pout, net_power = self.get_net_power()

        # 4. 电流与充放电方向联动
        if self.bat_volt > 0:
            # 净功率折算为电池电流 (0.01A)
            # P(W), bat_volt(0.01V)
            # I(A) = P / (bat_volt / 100) = (P * 100) / bat_volt
            # I(0.01A) = I(A) * 100 = (P * 10000) / bat_volt
            calc_curr = int((net_power * 10000) / self.bat_volt)
            self.bat_curr = clamp_i16(calc_curr)

    def get_net_power(self) -> tuple[int, int, int]:
        """返回 (总输入W, 总输出W, 净功率W)"""
        total_pin = 0
        if self.mppt_state == DEV_STATE_WORK:
            total_pin += int(self.pv_pwr / 10)
        if self.dcac_chg_state == DEV_STATE_WORK:
            total_pin += self.ac_in_pwr

        total_pout = 0
        if self.dcac_dischg_state == DEV_STATE_WORK:
            total_pout += self.ac_out_pwr
        if self.usb_state == DEV_STATE_WORK:
            total_pout += self.usb_total_pwr
        if self.dc_state == DEV_STATE_WORK:
            total_pout += self.dc_total_pwr

        net_power = total_pin - total_pout
        return total_pin, total_pout, net_power

    def apply_preset_scenario(self, name: str):
        """应用典型工况预设"""
        if name == 'discharge_1500w':
            # 1500W 纯逆变大放电工况 (光伏停, 市电停, 逆变1500W, 净功率 -1504W, 电池电流 -2937 / -29.37A)
            self.mppt_state = DEV_STATE_SHUTDOWN
            self.pv_pwr = 0
            self.pv_curr = 0
            self.dcac_chg_state = DEV_STATE_SHUTDOWN
            self.ac_in_pwr = 0
            self.dcac_dischg_state = DEV_STATE_WORK
            self.ac_out_pwr = 1504
            self.ac_out_curr = int(1504 * 10 / 220)
            self.usb_state = DEV_STATE_SHUTDOWN
            self.usb_total_pwr = 0
            self.dc_state = DEV_STATE_SHUTDOWN
            self.dc_total_pwr = 0
            self.bat_volt = 5120
            self.bat_curr = clamp_i16(int((-1504 * 10000) / 5120))
        elif name == 'micro_balance':
            # 微功率抵消待机 (光伏约 598W, 逆变约 616W, 净功率 -18W, 电流约 -0.35A / Raw: -35)
            self.mppt_state = DEV_STATE_WORK
            self.mppt_chg_pwr_set = 600
            self.pv_pwr = 5980
            self.pv_volt = 650
            self.pv_curr = 923
            self.dcac_chg_state = DEV_STATE_SHUTDOWN
            self.ac_in_pwr = 0
            self.dcac_dischg_state = DEV_STATE_WORK
            self.ac_out_pwr = 616
            self.ac_out_curr = 28
            self.usb_state = DEV_STATE_SHUTDOWN
            self.usb_total_pwr = 0
            self.dc_state = DEV_STATE_SHUTDOWN
            self.dc_total_pwr = 0
            self.bat_volt = 5120
            self.bat_curr = clamp_i16(int((-18 * 10000) / 5120))
        elif name == 'fast_charge':
            # 全功率快充 (光伏 598W + 市电 990W, 逆变关, 净充电 +1588W, 电流约 +31.02A / Raw: +3102)
            self.mppt_state = DEV_STATE_WORK
            self.mppt_chg_pwr_set = 600
            self.pv_pwr = 5980
            self.pv_volt = 650
            self.pv_curr = 923
            self.dcac_chg_state = DEV_STATE_WORK
            self.dcac_chg_pwr_set = 1000
            self.ac_in_pwr = 990
            self.dcac_dischg_state = DEV_STATE_SHUTDOWN
            self.ac_out_pwr = 0
            self.usb_state = DEV_STATE_SHUTDOWN
            self.usb_total_pwr = 0
            self.dc_state = DEV_STATE_SHUTDOWN
            self.dc_total_pwr = 0
            self.bat_volt = 5120
            self.bat_curr = clamp_i16(int((1588 * 10000) / 5120))
        elif name == 'standby_zero':
            # 零功率静置待机 (全部支路关断, 净功率 0W, 电流 0.00A / Raw: 0)
            self.mppt_state = DEV_STATE_SHUTDOWN
            self.pv_pwr = 0
            self.pv_curr = 0
            self.dcac_chg_state = DEV_STATE_SHUTDOWN
            self.ac_in_pwr = 0
            self.dcac_dischg_state = DEV_STATE_SHUTDOWN
            self.ac_out_pwr = 0
            self.usb_state = DEV_STATE_SHUTDOWN
            self.usb_total_pwr = 0
            self.dc_state = DEV_STATE_SHUTDOWN
            self.dc_total_pwr = 0
            self.bat_curr = 0

    def get_flow_direction(self) -> int:
        """返回流向: 0=待机, 1=充电, 2=放电"""
        if self.bat_curr > 50:
            return 1
        elif self.bat_curr < -50:
            return 2
        return 0

    def get_active_alarm_count(self) -> int:
        """活动告警统计"""
        cnt = 0
        if self.sys_err_code != 0: cnt += 1
        if self.usb_err_bit != 0: cnt += 1
        if self.dc_err_bit != 0: cnt += 1
        if self.dcac_err_l != 0 or self.dcac_err_h != 0: cnt += 1
        if self.mppt_err_l != 0 or self.mppt_err_h != 0: cnt += 1
        return cnt

    def handle_switch_command(self, obj: int, action: int) -> int:
        """
        处理开关控制指令
        返回操作后的实际状态 (1=开/工作, 0=关)
        """
        attr_map = {
            SW_OBJ_SYSTEM: 'sys_state',
            SW_OBJ_USB: 'usb_state',
            SW_OBJ_LED: 'led_state',
            SW_OBJ_DCAC_DISCHG: 'dcac_dischg_state',
            SW_OBJ_DC12V: 'dc_state',
            SW_OBJ_DCAC_CHG: 'dcac_chg_state',
        }
        if obj not in attr_map:
            return 0

        attr = attr_map[obj]
        cur_val = getattr(self, attr)
        cur_is_on = (cur_val == DEV_STATE_WORK)

        if action == SW_ACT_TOGGLE:
            new_is_on = not cur_is_on
        elif action == SW_ACT_ON:
            new_is_on = True
        else:
            new_is_on = False

        new_val = DEV_STATE_WORK if new_is_on else DEV_STATE_SHUTDOWN
        setattr(self, attr, new_val)

        # 联动关闭总开关时全部关闭
        if obj == SW_OBJ_SYSTEM and not new_is_on:
            self.usb_state = DEV_STATE_SHUTDOWN
            self.led_state = DEV_STATE_SHUTDOWN
            self.dcac_dischg_state = DEV_STATE_SHUTDOWN
            self.dc_state = DEV_STATE_SHUTDOWN
            self.dcac_chg_state = DEV_STATE_SHUTDOWN

        return 1 if new_is_on else 0

    def set_charging_power(self, obj: int, pwr_w: int) -> bool:
        """设定充电功率: obj=0为MPPT, obj=1为DCAC"""
        if obj == 0:
            self.mppt_chg_pwr_set = pwr_w
            return True
        elif obj == 1:
            self.dcac_chg_pwr_set = pwr_w
            self.ac_in_pwr = pwr_w
            return True
        return False

    def inject_fault(self, fault_type: str, enable: bool = True):
        """
        故障注入接口，方便全链路联动测试迪文屏报警状态
        """
        if fault_type == 'clear_all':
            self.sys_err_code = 0
            self.bms_err_code_u64 = 0
            self.dcac_err_code_u32 = 0
            self.mppt_err_code_u32 = 0
            self.usb_err_bit = 0
            self.dc_err_bit = 0
            self.dcac_err_l = 0
            self.dcac_err_h = 0
            self.mppt_err_l = 0
            self.mppt_err_h = 0
            self.sys_state = DEV_STATE_WORK
            self.dcac_dischg_state = DEV_STATE_WORK
            self.mppt_state = DEV_STATE_WORK
            self.usb_state = DEV_STATE_WORK
            self.dc_state = DEV_STATE_WORK
            self.bat_volt = 5120
            self.sys_temp_max = 36
            self.sys_temp_min = 22
            return

        bit_map = {
            'sys_ot': 0x0001,
            'sys_ut': 0x0002,
            'bus_ov': 0x0004,
            'bus_uv': 0x0008,
            'sys_ol': 0x0010,
        }

        if fault_type in bit_map:
            mask = bit_map[fault_type]
            if enable:
                self.sys_err_code |= mask
                if fault_type == 'sys_ot': self.sys_temp_max = 68
                elif fault_type == 'sys_ut': self.sys_temp_min = -15
                elif fault_type == 'bus_ov': self.bat_volt = 5900
                elif fault_type == 'bus_uv': self.bat_volt = 4150
            else:
                self.sys_err_code &= ~mask

        elif fault_type == 'bms_fault':
            self.bms_err_code_u64 = 0x0000000100000001 if enable else 0

        elif fault_type == 'dcac_fault':
            if enable:
                self.dcac_err_code_u32 = 0x00000C00
                self.dcac_err_l = 0x0020
                self.dcac_dischg_state = DEV_STATE_FAULT
            else:
                self.dcac_err_code_u32 = 0
                self.dcac_err_l = 0
                self.dcac_dischg_state = DEV_STATE_WORK

        elif fault_type == 'mppt_fault':
            if enable:
                self.mppt_err_code_u32 = 0x00000003
                self.mppt_err_l = 0x0001
                self.mppt_state = DEV_STATE_FAULT
            else:
                self.mppt_err_code_u32 = 0
                self.mppt_err_l = 0
                self.mppt_state = DEV_STATE_WORK

        elif fault_type == 'usb_fault':
            self.usb_err_bit = 0x06 if enable else 0

        elif fault_type == 'dc_fault':
            self.dc_err_bit = 0x05 if enable else 0
