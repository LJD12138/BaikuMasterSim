# -*- coding: utf-8 -*-
"""
host_handler.py - Host V2 / V2.1 指令分发

严格实现 01_Host分册_V2 §2~§16 的"约定不回复"规则：
  0x00 心跳、0x01 长度/对象/控制值非法、0x40 长度/对象/超功率、
  0x44(0x01) RTC、0x80 未定义项、V2.1 已删除指令
均静默无应答，绝不返回错误帧（0x82 写只读项或模块 0x02 返回 0x83 [0xFF]）。

Reply = (cmd, payload, sn)，由引擎统一填 ADDR。
"""

from __future__ import annotations

import struct
from typing import List, Optional, Union

from ...protocol.codec import BaikuFrame, RawBytesPacket
from ...protocol.common import (
    CaliObj, CommonOpResult, DevState, InOutState, MemParamErr, SysSetCmd,
    SysSetResult, SwitchObject,
)
from ...protocol import host_codec as hc
from ...protocol import legacy_host_codec as lc

Reply = tuple

SWITCH_OBJ_SUPPORTED = {0x00, 0x01, 0x02, 0x03, 0x04, 0x05}
SWITCH_IO_OBJS = {0x03, 0x05}          # 逆变放电 / 逆变充电 回 InOutState_E

# Host V2 0x88 子模块对象 → 设备状态字段（对象 0x00/0x01 为 Host 自身）
MODULE_STATE_ATTRS = {
    0x02: 'bms_state',
    0x04: 'dcac_state',
    0x05: 'megmeet_ac_state',
    0x06: 'megmeet_dc_state',
}


class HostHandler:
    def __init__(self, device, profile, mem_store, ota, log, health, bms_mem=None):
        self.device = device
        self.profile = profile
        self.mem = mem_store
        self.ota = ota
        self.log = log
        self.health = health
        self.bms_mem = bms_mem           # 内置 BMS 记忆参数透传（0x80 模块 0x02）
        self.last_rx_cmd: Optional[int] = None

    @property
    def is_v21(self) -> bool:
        return self.profile.version == 'v2.1'

    @property
    def version(self) -> str:
        return self.profile.version

    # ==================================================================
    def handle(self, frame: BaikuFrame) -> List[Union[Reply, RawBytesPacket]]:
        cmd, p, sn = frame.cmd, frame.payload, frame.sn
        self.last_rx_cmd = cmd
        d = self.device

        if self.version == 'v1':
            return self._handle_v1(cmd, p, sn)
        if self.version == 'v1.1':
            return self._handle_v11(cmd, p, sn)

        if cmd == 0x00:                                       # 心跳：不回复
            return []

        # ---------------- 开关控制 ----------------
        if cmd == 0x01:
            return self._on_switch(p, sn)

        # ---------------- 模块状态 / 时间同步（V2.1 已删除） ----------------
        if cmd == 0x03:
            if self.is_v21 or len(p) != 2:
                return []
            offset, count = p[0], p[1]
            if offset > 0x09 or not 1 <= count <= 8:
                return []
            return [(0x04, hc.pack_module_states(d, offset, count), sn)]

        if cmd == 0x05:
            if self.is_v21 or len(p) != 7:
                return []
            d.set_rtc(*p[:7])
            return [(0x06, bytes([CommonOpResult.OK]), sn)]

        # ---------------- 遥测查询 ----------------
        if cmd == 0x07:
            return [(0x08, hc.pack_overview(d), sn)]

        if cmd == 0x09:
            single = (not self.is_v21) and len(p) >= 1 and p[0] == 0x01
            return [(0x0A, hc.pack_bms(d, single), sn)]

        if cmd == 0x0B:
            return [(0x0C, hc.pack_dcac(d), sn)]

        if cmd == 0x0D:
            return [(0x0E, hc.pack_mppt(d), sn)]

        if cmd == 0x0F:
            payload = hc.pack_usb_v21(d) if self.is_v21 else hc.pack_usb_v2(d)
            return [(0x10, payload, sn)]

        if cmd == 0x11:
            return [(0x12, hc.pack_dc(d), sn)]

        if cmd == 0x13:
            return [(0x14, hc.pack_system(d), sn)]

        # ---------------- 充电功率 / 校准 ----------------
        if cmd == 0x40:
            return self._on_chg_pwr(p, sn)

        if cmd == 0x44:
            return self._on_cali(p, sn)

        # ---------------- 记忆参数 ----------------
        if cmd == 0x80:
            return self._on_mem_read(p, sn)

        if cmd == 0x82:
            return self._on_mem_write(p, sn)

        # ---------------- Print 掩码 ----------------
        if cmd == 0x84:
            if len(p) != 5:
                return []
            obj = p[0]
            mask = int.from_bytes(p[1:5], 'little')
            if obj == 0x00:
                d.print_mask_app = mask
            elif obj == 0x01:
                d.print_mask_boot = mask
            else:
                return []
            return [(0x85, bytes([CommonOpResult.OK]), sn)]

        if cmd == 0x86:
            obj = p[0] if p else 0
            mask = d.print_mask_app if obj == 0x00 else d.print_mask_boot
            return [(0x87, hc.pack_print_ack(obj, mask), sn)]

        # ---------------- 系统设置 / 升级入口 ----------------
        if cmd == 0x88:
            return self._on_sys_set(p, sn)

        # ---------------- 日志 ----------------
        if cmd == 0x8A:
            return self.log.unlock(p, sn=sn)

        if cmd == 0xB4:
            return self.log.request_all(p, _now(), sn=sn)

        if cmd == 0xB6:
            return self.log.read_slot(p, sn=sn)

        if cmd == 0xB8:
            return self.log.reset(p, _now(), external_bms=True, sn=sn)

        # ---------------- 健康监控 ----------------
        if cmd == 0xD4:
            return self.health.handle(p, _now(), sn=sn)

        # ---------------- 固件升级 ----------------
        if 0xC0 <= cmd <= 0xC8:
            return self.ota.handle(cmd, p, sn, _now())

        return []

    # ==================================================================
    # Host V1（0x0A 140B / 0x0C 64B / 0x0E 35B / 0x10 14B / 0x12 12B / 0x14 42B）
    # ==================================================================
    def _handle_v1(self, cmd: int, p: bytes, sn: int):
        d = self.device
        if cmd == 0x01:
            return self._legacy_switch(p, sn)
        if cmd == 0x07:
            return [(0x08, hc.pack_overview(d, v1=True), sn)]
        if cmd == 0x09:
            return [(0x0A, lc.pack_bms_v1(d), sn)]
        if cmd == 0x0B:
            return [(0x0C, lc.pack_dcac_v1(d), sn)]
        if cmd == 0x0D:
            return [(0x0E, lc.pack_mppt_v1(d), sn)]
        if cmd == 0x0F:
            return [(0x10, lc.pack_usb_v1(d), sn)]
        if cmd == 0x11:
            return [(0x12, lc.pack_dc_v1(d), sn)]
        if cmd == 0x13:
            return [(0x14, lc.pack_system_v1(d), sn)]
        if cmd == 0x40:
            if len(p) != 2:
                return []
            pwr = int.from_bytes(p[:2], 'little')
            if pwr > 1600:
                return []
            d.mppt_chg_pwr_set = pwr
            return [(0x41, lc.pack_chg_pwr_v1(pwr), sn)]
        if cmd == 0x44:
            if p[:1] != b'\x00':
                return []
            return [(0x45, lc.pack_cali_v1(0), sn)]
        if cmd == 0x80:
            return [(0x81, lc.pack_verinfo(d), sn)]
        if cmd == 0x82:
            return [(0x83, bytes([0x00 if len(p) == 191 else 0xFF]), sn)]
        if cmd == 0x84:
            if len(p) != 4:
                return []
            d.print_mask_app = int.from_bytes(p[:4], 'little')
            return [(0x85, bytes([CommonOpResult.OK]), sn)]
        if cmd == 0x86:
            return [(0x87, lc.pack_print_mask(d.print_mask_app), sn)]
        if cmd == 0x88:
            return self._legacy_sys_set(p, sn)
        if cmd == 0xA0:
            return [(0xA1, lc.pack_bootinfo(d), sn)]
        if cmd == 0xA2:
            return [(0xA3, bytes([0x00 if len(p) == 104 else 0xFF]), sn)]
        if cmd == 0xB2:
            if len(p) != 2:
                return []
            return [(0xB3, lc.pack_app_info(d, p[1]), sn)]
        if 0xC0 <= cmd <= 0xC8:
            return self.ota.handle(cmd, p, sn, _now())
        return []

    # ==================================================================
    # Host V1.1（0x0A 57B / 0x0C 67B / 0x0E 44B / 0x10 19B / 0x14 41B）
    # ==================================================================
    def _handle_v11(self, cmd: int, p: bytes, sn: int):
        d = self.device
        if cmd == 0x01:
            return self._legacy_switch(p, sn)
        if cmd == 0x07:
            return [(0x08, hc.pack_overview(d), sn)]
        if cmd == 0x09:
            return [(0x0A, lc.pack_bms_v11(d), sn)]
        if cmd == 0x0B:
            return [(0x0C, lc.pack_dcac_v11(d), sn)]
        if cmd == 0x0D:
            return [(0x0E, lc.pack_mppt_v11(d), sn)]
        if cmd == 0x0F:
            return [(0x10, lc.pack_usb_v11(d), sn)]
        if cmd == 0x11:
            return [(0x12, lc.pack_dc_v11(d), sn)]
        if cmd == 0x13:
            return [(0x14, lc.pack_system_v11(d), sn)]
        if cmd == 0x40:
            if len(p) != 3:
                return []
            obj = p[0]
            pwr = int.from_bytes(p[1:3], 'little')
            if obj not in (0x00, 0x01) or pwr > 1600:
                return []
            d.set_charging_power(obj, pwr)
            return [(0x41, lc.pack_chg_pwr_v11(obj, pwr), sn)]
        if cmd == 0x44:
            return []                                   # V1.1 空实现
        if cmd == 0x80:
            if p[:3] != bytes([0x00, 0x00, 0x01]):
                return []
            data = hc.pack_host_ver_string(d.main_sw_ver, d.main_hw_ver)
            return [(0x81, hc.pack_mem_ack(p[:3], data), sn)]
        if cmd == 0x82:
            return [(0x83, bytes([0x00 if len(p) == 187 else 0xFF]), sn)]
        if cmd in (0x84, 0x86):
            if cmd == 0x84:
                if len(p) != 5 or p[0] != 0x00:
                    return []
                d.print_mask_app = int.from_bytes(p[1:5], 'little')
                return [(0x85, bytes([CommonOpResult.OK]), sn)]
            return [(0x87, hc.pack_print_ack(0x00, d.print_mask_app), sn)]
        if cmd == 0x88:
            return self._legacy_sys_set(p, sn)
        if 0xC0 <= cmd <= 0xC8:
            return self.ota.handle(cmd, p, sn, _now())
        return []

    def _legacy_switch(self, p: bytes, sn: int):
        if len(p) != 2:
            return []
        obj, act = p[0], p[1]
        if obj not in SWITCH_OBJ_SUPPORTED or act not in (0x00, 0x01):
            return []
        if self.version == 'v1' and obj == 0x05:
            return [(0x02, bytes([obj, act]), sn)]        # V1 固件未实现动作，仅回显
        self.device.handle_switch_command(obj, act)
        return [(0x02, bytes([obj, act]), sn)]

    def _legacy_sys_set(self, p: bytes, sn: int):
        if len(p) != 5:
            return [(0x89, bytes([SysSetResult.FAIL]), sn)]
        obj = p[0]
        if obj > 0x02:
            return []
        cmd_val = int.from_bytes(p[1:5], 'little')
        if obj == 0x02:
            # V1：Host 转发内部 0x88 给 BMS，BMS 对象不回 0x89；
            # V1.1（G2003）：发送接口为空实现，无动作、无 0x89。
            if self.version == 'v1':
                if cmd_val in (SysSetCmd.NEED_UPGRADE, 0x99999999):
                    self.device.bms_state = DevState.OTA
                elif cmd_val == SysSetCmd.INIT_FINISH:
                    self.device.bms_state = DevState.WORK
            return []
        self.device.boot_cmd = cmd_val
        if cmd_val == SysSetCmd.INIT_FINISH:
            self.device.boot_app_state = 2
            self.device.boot_app_fault_cnt = 0
            self.ota.exit_boot()
        # 0x88888888 不跳 BOOT；0xEFEFFEFE 在 V1.1 应复位，模拟器仅回 0x89；其余值均跳 BOOT
        if cmd_val not in (SysSetCmd.INIT_FINISH, SysSetCmd.INIT_APP_PARAM):
            self.ota.enter_boot()
        return [(0x89, bytes([SysSetResult.OK]), sn)]

    # ==================================================================
    def _on_switch(self, p: bytes, sn: int):
        if len(p) != 2:
            return []
        obj, act = p[0], p[1]
        if obj not in SWITCH_OBJ_SUPPORTED:
            return []
        if act not in (0x00, 0x01):
            return []
        state = self.device.handle_switch_command(obj, act)
        if state < 0:
            return []
        if self.is_v21:
            return [(0x02, bytes([obj, 1 if state in (DevState.WORK, InOutState.WORK) else 0]), sn)]
        return [(0x02, bytes([obj, state & 0xFF]), sn)]

    def _on_chg_pwr(self, p: bytes, sn: int):
        if len(p) != 3:
            return []
        obj = p[0]
        pwr = int.from_bytes(p[1:3], 'little')
        if obj == 0x00:
            rating = self.device.mppt_in_pwr_rating
        elif obj == 0x01:
            rating = self.device.dcac_in_pwr_rating
        else:
            return []
        if pwr > rating:
            return []
        self.device.set_charging_power(obj, pwr)
        return [(0x41, hc.pack_chg_pwr_ack(obj, pwr), sn)]

    def _on_cali(self, p: bytes, sn: int):
        obj = p[0] if p else None
        if obj != CaliObj.CURRENT:
            return []
        if self.is_v21:
            return [(0x45, hc.pack_cali_ack_v21(0), sn)]
        return [(0x45, hc.pack_cali_ack_v2(obj, 0), sn)]

    # ------------------------------------------------------------------
    def _on_mem_read(self, p: bytes, sn: int):
        if len(p) != 3:
            return []
        module, obj, item = p[0], p[1], p[2]

        if module == 0x02:
            if self.bms_mem is None:
                return []
            data = self.bms_mem.read(0x02, obj, item)
            if data is None:
                return []
            return [(0x81, hc.pack_mem_ack(p[:3], data), sn)]

        if self.is_v21:
            if module != 0x01:
                return []
            if obj != 0x00:
                return [(0x81, hc.pack_mem_ack(p[:3], b''), sn)]
            if item != 0x01:
                return []
        elif module not in (0x00, 0x01):
            return []

        data = self.mem.read(0x01, obj, item)
        if data is None:
            return []
        return [(0x81, hc.pack_mem_ack(p[:3], data), sn)]

    def _on_mem_write(self, p: bytes, sn: int):
        if self.is_v21:
            return []                                   # V2.1 未实现 0x82
        if len(p) < 3:
            return []
        module, obj, item = p[0], p[1], p[2]
        if module not in (0x00, 0x01):
            return [(0x83, bytes([0xFF]), sn)]
        err = self.mem.write(0x01, obj, item, p[3:])
        result = 0x00 if err == MemParamErr.OK else 0xFF
        return [(0x83, bytes([result]), sn)]

    # ------------------------------------------------------------------
    def _on_sys_set(self, p: bytes, sn: int):
        if len(p) != 5:
            return [(0x89, bytes([SysSetResult.FAIL]), sn)]
        obj = p[0]
        cmd_val = int.from_bytes(p[1:5], 'little')
        if obj in (0x00, 0x01):
            if cmd_val == SysSetCmd.NEED_UPGRADE:
                self.ota.enter_boot()
            elif cmd_val == SysSetCmd.INIT_FINISH:
                self.device.init_finish = 0xFFFF
                self.ota.exit_boot()
            return [(0x89, bytes([SysSetResult.OK]), sn)]
        attr = MODULE_STATE_ATTRS.get(obj)
        if attr is None:
            return [(0x89, bytes([SysSetResult.FAIL]), sn)]
        if cmd_val == SysSetCmd.NEED_UPGRADE:
            setattr(self.device, attr, DevState.OTA)
        elif cmd_val == SysSetCmd.INIT_FINISH:
            setattr(self.device, attr, DevState.WORK)
        return [(0x89, bytes([SysSetResult.OK]), sn)]

    # ==================================================================
    def poll(self, now: float):
        out = []
        out.extend(self.log.poll(now))
        out.extend(self.ota.poll(now))
        return out


def _now() -> float:
    import time
    return time.monotonic()
