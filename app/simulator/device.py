# -*- coding: utf-8 -*-
"""
device.py - 统一虚拟设备物理状态模型

同时承载 Host / BMS / MPPT 三种角色的物理量：整机支路功率、16 串单体、
AFE 状态、并机从机池与全部错误位图。故障注入函数同步更新所有关联位图与
模块状态，避免"注入了但报文仍是 0"。
"""

from __future__ import annotations

import math
import random
import time
from dataclasses import dataclass, field
from typing import Dict, List, Set

from ..protocol.common import (
    BatState, BmsWorkState, DevState, InOutState, ParaMode, ParaWorkState,
    SwitchObject, errcode_u_from_bms_err, i16, pack_state_t, u16, u8,
)

CELL_COUNT = 16
PARA_SLOT_COUNT = 16          # 槽 0~14 从机，槽 15 主机
PARA_MASTER_SLOT = 15


@dataclass
class ParaSlot:
    """并机槽位记录（驱动 Host 0x0A、BMS 内部 0x08、0x18、0x1A）"""
    online: bool = False
    dev_id: int = 0
    uid: bytes = b'\x01\x02\x03\x04\x05\x06\x07\x08\x09\x0A\x0B\x0C'
    soc: int = 80
    state: int = 0x13       # ParaDevState_N：bit0 充电许可、bit1 放电许可、bit2~7 并机状态
    volt: int = 5120
    curr: int = 0
    cap: int = 1000         # 0.1Ah
    max_chg_pwr: int = 800
    max_dsg_pwr: int = 1000
    err: int = 0
    temp_max: int = 30
    temp_min: int = 28
    cell_max_mv: int = 3335
    cell_min_mv: int = 3305
    use_time: int = 120


@dataclass
class VirtualDeviceState:
    # ---------------- 模块运行状态 ----------------
    sys_state: int = DevState.WORK
    usb_state: int = DevState.WORK
    led_state: int = DevState.WORK
    dcac_state: int = DevState.WORK
    dc_state: int = DevState.WORK
    mppt_state: int = DevState.WORK
    bms_state: int = DevState.WORK
    host_state: int = DevState.WORK
    megmeet_ac_state: int = DevState.WORK
    megmeet_dc_state: int = DevState.WORK

    # 逆变充/放与 BMS MOS 使用 InOutState_E
    dcac_chg_state: int = InOutState.WORK
    dcac_dischg_state: int = InOutState.WORK
    chg_mos_state: int = InOutState.WORK
    dsg_mos_state: int = InOutState.WORK
    prechg_mos_state: int = InOutState.OFF
    limit_curr_on: int = 1
    thermal_state: int = DevState.WORK

    # ---------------- 电池核心参数 ----------------
    bat_volt: int = 5120          # 0.01V
    bat_curr: int = 1550          # 0.01A，正充负放
    soc: int = 85
    soh: int = 100
    chg_perm: int = 1
    dsg_perm: int = 1
    log_lock: bool = False
    bat_temp_max: int = 28
    bat_temp_min: int = 24
    chg_full_min: int = 45
    dsg_empty_min: int = 0
    cycle_cnt: int = 38
    full_cap_ah: float = 100.0
    chg_cap_as: float = 288000.0
    dsg_cap_as: float = 72000.0
    full_cap_as: float = 360000.0
    algo_soc_avg: int = 8500      # 0.01%
    algo_soc_min: int = 8400
    algo_soc_max: int = 8600
    algo_soh: int = 9900
    ocv_cal_active: int = 0
    algo_degraded: int = 0
    bat_state: int = BatState.NORMAL

    # ---------------- 16 串单体 / AFE ----------------
    cell_volts_mv: List[int] = field(default_factory=list)
    cell_soc: List[int] = field(default_factory=list)
    cell_delta_q: List[int] = field(default_factory=list)   # asCellDeltaQ_x100
    cell_temps_c: List[int] = field(default_factory=lambda: [28, 27, 29])
    mos_temp_c: int = 32
    board_temp_c: int = 33
    afe_state: int = 0x13         # bit0 放电MOS bit1 充电MOS bit2 预充 bit3 放电中 bit4 充电中
    bal_state: int = 0            # 0x1E usBalState 均衡位图
    cadc_curr: int = 0            # 0.01A

    # ---------------- 设定功率 / 支路功率 ----------------
    mppt_chg_pwr_set: int = 600
    dcac_chg_pwr_set: int = 1000
    mppt_in_pwr_rating: int = 1600
    dcac_in_pwr_rating: int = 2000

    pv_volt: int = 650            # 0.1V（Host V2/V1.1 口径）
    pv_curr: int = 923            # 0.01A
    pv_pwr: int = 5980            # 0.1W
    pv_temp: int = 38
    mppt_work_mode: int = 1       # MpptWorkMode_E：1=PV/太阳能
    chg_channel: int = 2          # 0 未开启 / 1 限流模块 / 2 充电 MOS
    pcb_temp: int = 45
    sys_task_id: int = 0
    comm_task_id: int = 0
    mppt_sw_ver: str = 'MPPT_V1_0_0'
    mppt_in_type: int = 2         # MpptRx_T.inType：2=PV/太阳能（与 eWorkMode 语义相反）

    ac_in_volt: int = 2200        # 0.1V
    ac_in_curr: int = 45
    ac_in_pwr: int = 990
    ac_in_freq: int = 500
    ac_out_volt: int = 2200
    ac_out_curr: int = 28
    ac_out_pwr: int = 616
    ac_out_freq: int = 500
    dcac_temp_max: int = 35
    dcac_temp_min: int = 25

    usb_in_volt: int = 120
    usb_in_curr: int = 35
    usb_total_pwr: int = 42
    usb_wireless_pwr: int = 15
    usb_typec_pwr: int = 27
    usb_temp: int = 32

    dc_in_volt: int = 120
    dc_in_curr: int = 25
    dc_out_volt: int = 120
    dc_out_curr: int = 25
    dc_total_pwr: int = 30
    dc_temp: int = 30

    sys_temp_max: int = 36
    sys_temp_min: int = 22
    sys_temp_board: int = 29
    sys_bus_volt_max: int = 584
    sys_bus_volt_min: int = 432
    sys_power_type: int = 2       # SysPowerType_E: 2=主控命令开机
    init_finish: int = 0x3FFF

    # ---------------- 错误位图（区分两套 BMS 位序） ----------------
    sys_err_code: int = 0            # SysErrCode_U
    bms_ext_err_u32: int = 0         # BmsErrCode_N（BMS 外部链路）
    bms_host_err_u32: int = 0        # ErrCode_U（Host 汇总 / 内部链路）
    bms_host_err_u64: int = 0        # Host 0x0A 的 uint64
    afe_err_u16: int = 0             # AfeErrCode_N
    dcac_err_u32: int = 0
    dcac_rx_errs: List[int] = field(default_factory=lambda: [0, 0, 0, 0])
    mppt_err_u32: int = 0
    mppt_rx_err_u16: int = 0
    usb_err_u16: int = 0
    dc_err_u8: int = 0
    _active_bms_faults: Set[str] = field(default_factory=set)

    # ---------------- 并机槽位 ----------------
    para_slots: List[ParaSlot] = field(default_factory=list)
    para_online_num: int = 1
    para_dev_state: int = DevState.WORK
    para_work_state: int = ParaWorkState.MASTER
    para_mode: int = ParaMode.CHG
    para_self_id: int = 0            # S 型从机本机并机 ID（未分配时 0x0F）

    # ---------------- 版本与记忆 ----------------
    main_sw_ver: str = "HS803_Ver_2_2_4(230V)"
    main_hw_ver: str = "HS803_HW_1_0"
    bms_sw_ver: str = "BMS_16S_100AH_EXP_M_Ver_8_0_1"
    bms_hw_ver: str = "BMS_16S_HW_1_0"
    dcac_sw_ver: int = 0x0001
    dcac_sw_ver2: int = 0x0203
    dcac_ac_ver: int = 0x0001
    dcac_ac_ver2: int = 0x0203
    build_date: str = "Dec 12 2026"
    build_time: str = "17:30:00"
    uid_words: List[int] = field(default_factory=lambda: [0x0031, 0x0037, 0x3231,
                                                          0x3435, 0x3637, 0x3839])

    print_mask_app: int = 0x0001FFFF
    print_mask_boot: int = 0x0001FFFF
    boot_cmd: int = 0                # Host V1 0x88 写入的 BootInfo.ulCmd
    boot_app_state: int = 2          # 2=当前完整可用
    boot_app_fault_cnt: int = 0

    # ---------------- 虚拟 RTC（0x05 同步 / 0x44(0x01) 校准共用） ----------------
    rtc_year: int = 26
    rtc_week: int = 1
    rtc_month: int = 12
    rtc_day: int = 12
    rtc_hour: int = 17
    rtc_minute: int = 30
    rtc_second: int = 0

    # ---------------- 动态演化 ----------------
    auto_tick_enabled: bool = True
    last_tick_time: float = 0.0
    uptime_ms: int = 0
    _cell_ripple: List[int] = field(default_factory=lambda: [0] * CELL_COUNT, repr=False)
    _pv_volt_ripple: int = field(default=0, repr=False)

    def __post_init__(self):
        if not self.cell_volts_mv:
            base = self.bat_volt * 10 // CELL_COUNT      # 0.01V -> mV
            self.cell_volts_mv = [base + (i % 5) - 2 for i in range(CELL_COUNT)]
        if not self.cell_soc:
            self.cell_soc = [self.soc] * CELL_COUNT
        if not self.cell_delta_q:
            self.cell_delta_q = [0] * CELL_COUNT
        if not self.para_slots:
            self.para_slots = [ParaSlot(dev_id=i) for i in range(PARA_SLOT_COUNT)]
            self.para_slots[PARA_MASTER_SLOT].online = True
            self.para_slots[PARA_MASTER_SLOT].state = 0x13
        self.last_tick_time = time.monotonic()

    # ==================================================================
    # 物理量派生
    # ==================================================================
    def recompute_total_from_cells(self):
        self.bat_volt = u16(sum(self.cell_volts_mv) // 10)

    def distribute_total_to_cells(self, total_001v: int, spread_mv: int = 2):
        """按目标总压重排 16 串单体（制造压差时用 spread_mv 控制极差）"""
        per = total_001v * 10 // CELL_COUNT
        self.cell_volts_mv = [per + ((i * 7) % (spread_mv * 2 + 1)) - spread_mv
                              for i in range(CELL_COUNT)]
        self.recompute_total_from_cells()

    @property
    def cell_max_mv(self) -> int:
        return max(self.cell_volts_mv)

    @property
    def cell_min_mv(self) -> int:
        return min(self.cell_volts_mv)

    @property
    def cell_max_idx(self) -> int:
        return self.cell_volts_mv.index(max(self.cell_volts_mv))

    @property
    def cell_min_idx(self) -> int:
        return self.cell_volts_mv.index(min(self.cell_volts_mv))

    @property
    def bat_power_w(self) -> int:
        return int(self.bat_volt * self.bat_curr / 10000)

    @property
    def out_curr_centi_a(self) -> int:
        """MPPT 输出电流（0.01A）= P(0.1W)/10 / (U(0.01V)/100) * 100"""
        if self.bat_volt <= 0:
            return 0
        return u16(int(self.pv_pwr * 1000 / self.bat_volt))

    @property
    def work_state(self) -> int:
        if self.bat_curr > 50:
            return BmsWorkState.CHG
        if self.bat_curr < -50:
            return BmsWorkState.DISCHG
        return BmsWorkState.NULL

    @property
    def perm_byte(self) -> int:
        return (1 if self.chg_perm else 0) | (2 if self.dsg_perm else 0)

    @property
    def state_t(self) -> int:
        """State_T：bit1 为放电反逻辑，bit2 日志锁，bit8~15 系统状态"""
        return pack_state_t(self.chg_perm, self.dsg_perm, self.log_lock, self.sys_state)

    def set_rtc(self, year: int, week: int, month: int, day: int,
                hour: int, minute: int, second: int):
        self.rtc_year, self.rtc_week = year, week
        self.rtc_month, self.rtc_day = month, day
        self.rtc_hour, self.rtc_minute, self.rtc_second = hour, minute, second

    def get_net_power(self):
        """返回 (总输入W, 总输出W, 净功率W)"""
        total_pin = 0
        if self.mppt_state == DevState.WORK:
            total_pin += int(self.pv_pwr / 10)
        if self.dcac_chg_state == InOutState.WORK:
            total_pin += self.ac_in_pwr

        total_pout = 0
        if self.dcac_dischg_state == InOutState.WORK:
            total_pout += self.ac_out_pwr
        if self.usb_state == DevState.WORK:
            total_pout += self.usb_total_pwr
        if self.dc_state == DevState.WORK:
            total_pout += self.dc_total_pwr
        return total_pin, total_pout, total_pin - total_pout

    def get_flow_direction(self) -> int:
        if self.bat_curr > 50:
            return 1
        if self.bat_curr < -50:
            return 2
        return 0

    def get_active_alarm_count(self) -> int:
        return sum(1 for v in (self.sys_err_code, self.usb_err_u16, self.dc_err_u8,
                               self.dcac_err_u32, self.mppt_err_u32,
                               self.bms_ext_err_u32 | self.bms_host_err_u32) if v)

    # ==================================================================
    # 动态演化
    # ==================================================================
    def tick(self):
        if not self.auto_tick_enabled:
            return
        now = time.monotonic()
        dt = now - self.last_tick_time
        if dt < 0.5:
            return
        self.last_tick_time = now
        self.uptime_ms += int(dt * 1000)

        # 单体有界纹波（±3mV 内不累积漂移），总压联动
        for i in range(CELL_COUNT):
            step = random.choice((-1, 0, 0, 1))
            nxt = self._cell_ripple[i] + step
            if -3 <= nxt <= 3:
                self._cell_ripple[i] = nxt
                self.cell_volts_mv[i] = max(0, self.cell_volts_mv[i] + step)
        self.recompute_total_from_cells()

        if self.mppt_state == DevState.WORK and self.mppt_chg_pwr_set > 0:
            self.pv_pwr = max(0, self.mppt_chg_pwr_set * 10 + random.randint(-15, 15))
            if self.pv_volt > 0:
                v_step = random.randint(-2, 2)
                v_nxt = self._pv_volt_ripple + v_step
                if -5 <= v_nxt <= 5:
                    self._pv_volt_ripple = v_nxt
                    self.pv_volt = max(1, self.pv_volt + v_step)
                # I(0.01A) = P(W) / U(V) * 100 = (pv_pwr/10) / (pv_volt/10) * 100
                self.pv_curr = u16(int(self.pv_pwr * 100 / self.pv_volt))
        else:
            self.pv_pwr = 0
            self.pv_curr = 0

        _, _, net_power = self.get_net_power()
        if self.bat_volt > 0:
            self.bat_curr = i16(int(net_power * 10000 / self.bat_volt))

        for slot in self.para_slots:
            if slot.online:
                slot.volt = u16(self.bat_volt + random.randint(-3, 3))

    # ==================================================================
    # 开关控制
    # ==================================================================
    def handle_switch_command(self, obj: int, action: int) -> int:
        """返回操作后的实际状态值（含义随对象类型不同）"""
        if obj == SwitchObject.SYSTEM:
            return self._apply_dev_switch('sys_state', action)
        if obj == SwitchObject.USB:
            return self._apply_dev_switch('usb_state', action)
        if obj == SwitchObject.LIGHT:
            return self._apply_dev_switch('led_state', action)
        if obj == SwitchObject.DC:
            return self._apply_dev_switch('dc_state', action)
        if obj == SwitchObject.DCAC:
            return self._apply_io_switch('dcac_dischg_state', action)
        if obj == SwitchObject.DCAC_CHG:
            return self._apply_io_switch('dcac_chg_state', action)
        if obj == SwitchObject.MPPT_CHG:
            return self._apply_dev_switch('mppt_state', action)
        if obj == SwitchObject.CHG_MOS:
            return self._apply_io_switch('chg_mos_state', action)
        if obj == SwitchObject.DSG_MOS:
            return self._apply_io_switch('dsg_mos_state', action)
        if obj == SwitchObject.LIMIT_CURR:
            if action == 0xFF:
                self.limit_curr_on = 0 if self.limit_curr_on else 1
            else:
                self.limit_curr_on = 1 if action else 0
            return self.limit_curr_on
        if obj == SwitchObject.THERMAL:
            return self._apply_dev_switch('thermal_state', action)
        return -1

    def _apply_dev_switch(self, attr: str, action: int) -> int:
        cur_on = getattr(self, attr) == DevState.WORK
        new_on = (not cur_on) if action == 0xFF else bool(action)
        setattr(self, attr, DevState.WORK if new_on else DevState.SHUT_DOWN)
        if attr == 'sys_state' and not new_on:
            for other in ('usb_state', 'led_state', 'dc_state', 'mppt_state'):
                setattr(self, other, DevState.SHUT_DOWN)
            self.dcac_dischg_state = InOutState.OFF
            self.dcac_chg_state = InOutState.OFF
        return getattr(self, attr)

    def _apply_io_switch(self, attr: str, action: int) -> int:
        cur_on = getattr(self, attr) == InOutState.WORK
        new_on = (not cur_on) if action == 0xFF else bool(action)
        setattr(self, attr, InOutState.WORK if new_on else InOutState.OFF)
        return getattr(self, attr)

    def set_charging_power(self, obj: int, pwr_w: int) -> bool:
        if obj == 0:
            self.mppt_chg_pwr_set = pwr_w
            return True
        if obj == 1:
            self.dcac_chg_pwr_set = pwr_w
            self.ac_in_pwr = pwr_w
            return True
        return False

    def set_para_online(self, num: int):
        """设置在线并机从机数量（0~15），槽 15 恒为在线主机"""
        self.para_online_num = max(1, min(PARA_SLOT_COUNT, num))
        for i in range(PARA_SLOT_COUNT - 1):
            slot = self.para_slots[i]
            slot.online = i < (self.para_online_num - 1)
            slot.soc = max(10, self.soc - 3 * (i + 1))
            slot.curr = self.bat_curr // max(1, self.para_online_num)
            slot.volt = u16(self.bat_volt)
        self.para_slots[PARA_MASTER_SLOT].online = True

    # ==================================================================
    # 典型工况
    # ==================================================================
    def apply_preset_scenario(self, name: str):
        if name == 'discharge_1500w':
            self.mppt_state = DevState.SHUT_DOWN
            self.pv_pwr = 0
            self.pv_curr = 0
            self.dcac_chg_state = InOutState.OFF
            self.ac_in_pwr = 0
            self.dcac_dischg_state = InOutState.WORK
            self.ac_out_pwr = 1504
            self.ac_out_curr = int(1504 * 10 / 220)
            self.usb_state = DevState.SHUT_DOWN
            self.usb_total_pwr = 0
            self.dc_state = DevState.SHUT_DOWN
            self.dc_total_pwr = 0
            self.distribute_total_to_cells(5120)
            self.bat_curr = i16(int(-1504 * 10000 / 5120))
        elif name == 'micro_balance':
            self.mppt_state = DevState.WORK
            self.mppt_chg_pwr_set = 600
            self.pv_pwr = 5980
            self.pv_volt = 650
            self.pv_curr = 923
            self.dcac_chg_state = InOutState.OFF
            self.ac_in_pwr = 0
            self.dcac_dischg_state = InOutState.WORK
            self.ac_out_pwr = 616
            self.ac_out_curr = 28
            self.usb_state = DevState.SHUT_DOWN
            self.usb_total_pwr = 0
            self.dc_state = DevState.SHUT_DOWN
            self.dc_total_pwr = 0
            self.distribute_total_to_cells(5120)
            self.bat_curr = i16(int(-18 * 10000 / 5120))
        elif name == 'fast_charge':
            self.mppt_state = DevState.WORK
            self.mppt_chg_pwr_set = 600
            self.pv_pwr = 5980
            self.pv_volt = 650
            self.pv_curr = 923
            self.dcac_chg_state = InOutState.WORK
            self.dcac_chg_pwr_set = 1000
            self.ac_in_pwr = 990
            self.dcac_dischg_state = InOutState.OFF
            self.ac_out_pwr = 0
            self.usb_state = DevState.SHUT_DOWN
            self.usb_total_pwr = 0
            self.dc_state = DevState.SHUT_DOWN
            self.dc_total_pwr = 0
            self.distribute_total_to_cells(5120)
            self.bat_curr = i16(int(1588 * 10000 / 5120))
        elif name == 'standby_zero':
            self.mppt_state = DevState.SHUT_DOWN
            self.pv_pwr = 0
            self.pv_curr = 0
            self.dcac_chg_state = InOutState.OFF
            self.ac_in_pwr = 0
            self.dcac_dischg_state = InOutState.OFF
            self.ac_out_pwr = 0
            self.usb_state = DevState.SHUT_DOWN
            self.usb_total_pwr = 0
            self.dc_state = DevState.SHUT_DOWN
            self.dc_total_pwr = 0
            self.bat_curr = 0

    # ==================================================================
    # 故障注入（同步所有关联位图与模块状态）
    # ==================================================================
    def inject_fault(self, fault_type: str, enable: bool = True):
        if fault_type == 'clear_all':
            self._clear_all_faults()
            return

        if fault_type in ('sys_ot', 'sys_ut', 'bus_ov', 'bus_uv', 'sys_ol'):
            self._inject_sys_fault(fault_type, enable)

        elif fault_type == 'bms_fault':
            if enable:
                self._active_bms_faults.add('bms_fault')
                self.bms_state = DevState.ERR
                self.chg_perm = 0
            else:
                self._active_bms_faults.discard('bms_fault')
                self.bms_state = DevState.WORK
                self.chg_perm = 1
            self._sync_bms_fault_bits()

        elif fault_type == 'afe_fault':
            self.afe_err_u16 = 0x0003 if enable else 0
            self.afe_state = 0x13 if enable else 0x03

        elif fault_type == 'cell_ov':
            self.cell_volts_mv[3] = 3650 if enable else 3330
            if enable:
                self._active_bms_faults.add('cell_ov')
            else:
                self._active_bms_faults.discard('cell_ov')
            self._sync_bms_fault_bits()
            self.recompute_total_from_cells()

        elif fault_type == 'cell_uv':
            self.cell_volts_mv[7] = 2750 if enable else 3330
            if enable:
                self._active_bms_faults.add('cell_uv')
            else:
                self._active_bms_faults.discard('cell_uv')
            self._sync_bms_fault_bits()
            self.recompute_total_from_cells()

        elif fault_type == 'dcac_fault':
            if enable:
                self.dcac_err_u32 = 0x00010000 | 0x00000010   # 模块丢失 + 过流
                self.dcac_rx_errs[0] = 0x0002                 # AC 侧过流
                self.dcac_dischg_state = InOutState.ERR
            else:
                self.dcac_err_u32 = 0
                self.dcac_rx_errs[0] = 0
                self.dcac_dischg_state = InOutState.WORK

        elif fault_type == 'mppt_fault':
            if enable:
                self.mppt_err_u32 = 0x00010001
                self.mppt_rx_err_u16 = 0x0001
                self.mppt_state = DevState.ERR
            else:
                self.mppt_err_u32 = 0
                self.mppt_rx_err_u16 = 0
                self.mppt_state = DevState.WORK

        elif fault_type == 'usb_fault':
            self.usb_err_u16 = 0x0006 if enable else 0

        elif fault_type == 'dc_fault':
            self.dc_err_u8 = 0x05 if enable else 0

    def _inject_sys_fault(self, fault_type: str, enable: bool):
        bit_map = {'sys_ot': 0x0001, 'sys_ut': 0x0002, 'bus_ov': 0x0004,
                   'bus_uv': 0x0008, 'sys_ol': 0x0010}
        mask = bit_map[fault_type]
        if enable:
            self.sys_err_code |= mask
            if fault_type == 'sys_ot':
                self.sys_temp_max = 68
            elif fault_type == 'sys_ut':
                self.sys_temp_min = -15
            elif fault_type == 'bus_ov':
                self.distribute_total_to_cells(5900)
            elif fault_type == 'bus_uv':
                self.distribute_total_to_cells(4150)
        else:
            self.sys_err_code &= ~mask
            if fault_type == 'sys_ot':
                self.sys_temp_max = 36
            elif fault_type == 'sys_ut':
                self.sys_temp_min = 22
            elif fault_type in ('bus_ov', 'bus_uv') and not (self.sys_err_code & 0x000C):
                self.distribute_total_to_cells(5120)

    def _sync_bms_fault_bits(self):
        masks = {'bms_fault': 0x00020001, 'cell_ov': 0x00020000, 'cell_uv': 0x00010000}
        code = 0
        for name in self._active_bms_faults:
            code |= masks[name]
        self._set_bms_ext(code)

    def _set_bms_ext(self, code: int):
        self.bms_ext_err_u32 = code
        self.bms_host_err_u32 = errcode_u_from_bms_err(code)
        self.bms_host_err_u64 = self.bms_host_err_u32

    def _set_bms_host(self, code: int):
        self.bms_host_err_u32 = code
        self.bms_host_err_u64 = code

    def _clear_all_faults(self):
        self._active_bms_faults.clear()
        self.sys_err_code = 0
        self.bms_ext_err_u32 = 0
        self.bms_host_err_u32 = 0
        self.bms_host_err_u64 = 0
        self.afe_err_u16 = 0
        self.dcac_err_u32 = 0
        self.dcac_rx_errs = [0, 0, 0, 0]
        self.mppt_err_u32 = 0
        self.mppt_rx_err_u16 = 0
        self.usb_err_u16 = 0
        self.dc_err_u8 = 0
        self.sys_state = DevState.WORK
        self.bms_state = DevState.WORK
        self.dcac_dischg_state = InOutState.WORK
        self.dcac_chg_state = InOutState.WORK
        self.mppt_state = DevState.WORK
        self.usb_state = DevState.WORK
        self.dc_state = DevState.WORK
        self.afe_state = 0x13
        self.chg_perm = 1
        self.dsg_perm = 1
        self.log_lock = False
        self.sys_temp_max = 36
        self.sys_temp_min = 22
        self.distribute_total_to_cells(5120)

    # ==================================================================
    # 单元测试/面板辅助
    # ==================================================================
    def para_records(self) -> List[ParaSlot]:
        return [s for s in self.para_slots if s.online]
