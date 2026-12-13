# -*- coding: utf-8 -*-
"""
bms_handler.py - BMS V3 指令分发（外部链路 / 内部链路）

按 02_BMS分册_V3 §18 区分双链路载荷：0x01/0x07 形态不同，0x09/0x0D/0x13/0xB0/
0xD0/0xD2/0xD6/0xD8 仅外部链路。所有"不回复"分支严格静默。
"""

from __future__ import annotations

from typing import List, Optional, Union

from ...protocol.codec import BaikuFrame, RawBytesPacket
from ...protocol.common import (
    CaliObj, CommonOpResult, DevState, InOutState, KEY_LOG_OP, MemParamErr, ParaWorkState,
    SysSetCmd, SysSetResult, SwitchObject,
)
from ...protocol import bms_codec as bc
from ...protocol import bms_legacy_codec as bl

CHG_PWR_LIMIT_EXTERNAL = 1600
PARA_PUSH_PERIOD_V1_SLAVE = 0.1      # V1 S：0x17 后约 100ms 持续上报 0x18
PARA_PUSH_PERIOD_V2 = 0.25           # V2 M/S：0x17 后约 250ms 持续上报 0x18


class BmsHandler:
    def __init__(self, device, profile, mem_store, ota, log, health, sox, calib, balance):
        self.device = device
        self.profile = profile
        self.mem = mem_store
        self.ota = ota
        self.log = log
        self.health = health
        self.sox = sox
        self.calib = calib
        self.balance = balance
        self.charge_request_ts = 0.0
        self.para_push_period = 0.0
        self.para_push_next = 0.0
        # 并机工作状态默认随角色：S 型从机为 SLAVE(2)，M 型主机为 MASTER(4)
        self.device.para_work_state = (ParaWorkState.SLAVE if self.profile.role == 'slave'
                                       else ParaWorkState.MASTER)

    @property
    def external(self) -> bool:
        return self.profile.link == 'external'

    @property
    def version(self) -> str:
        return self.profile.version

    @property
    def slave(self) -> bool:
        return self.profile.role == 'slave'

    # ==================================================================
    def handle(self, frame: BaikuFrame) -> List[Union[tuple, RawBytesPacket]]:
        cmd, p, sn = frame.cmd, frame.payload, frame.sn
        d = self.device

        # 0x18 持续上报仅在“最后一条指令为 0x17”期间有效
        if cmd != 0x17:
            self.para_push_period = 0.0

        if cmd == 0x00:
            return []

        if self.version == 'v1':
            return self._handle_v1(cmd, p, sn)
        if self.version == 'v2':
            return self._handle_v2(cmd, p, sn)

        if cmd == 0x01:
            return self._on_switch(p, sn)

        if cmd == 0x07:
            if len(p) != 1:
                return []
            if self.external:
                return [(0x08, bc.pack_overview_external(d), sn)]
            if p[0] in (0x10, 0x11):
                return [(0x08, bc.pack_overview_internal(d, p[0]), sn)]
            return []

        if cmd == 0x09:
            if not self.external or not p:
                return []
            if p[0] == 0x02:
                self.calib.refresh_keepalive(_now())
            payload = bc.pack_bms_param_v1(d) if p[0] == 0x00 else bc.pack_bms_param_v2(d)
            return [(0x0A, payload, sn)]

        if cmd == 0x0D:
            if not self.external or len(p) != 1:
                return []
            return [(0x0E, bc.pack_mppt(d), sn)]

        if cmd == 0x13:
            if not self.external or len(p) != 1:
                return []
            return [(0x14, bc.pack_system(d), sn)]

        if cmd == 0x17:
            if len(p) != 1:
                return []
            return [(0x18, bc.pack_para_task(d), sn)]

        if cmd == 0x19:
            if len(p) != 1 or p[0] > 15:
                return []
            return [(0x1A, bc.pack_para_record(d.para_slots[p[0]]), sn)]

        if cmd == 0x1B:
            if len(p) != 1:
                return []
            return [(0x1C, bc.pack_afe_task(d), sn)]

        if cmd == 0x1D:
            if len(p) != 1:
                return []
            return [(0x1E, bc.pack_afe_regs(d), sn)]

        if cmd == 0x40:
            return self._on_chg_pwr(p, sn)

        if cmd == 0x44:
            return self._on_cali(p, sn)

        if cmd == 0x80:
            return self._on_mem_read(p, sn)

        if cmd == 0x82:
            return self._on_mem_write(p, sn)

        if cmd == 0x84:
            if len(p) != 4:
                return [(0x85, bytes([0xFF]), sn)]
            d.print_mask_app = int.from_bytes(p, 'little')
            return [(0x85, bytes([CommonOpResult.OK]), sn)]
        if cmd == 0x86:
            return [(0x87, int(d.print_mask_app).to_bytes(4, 'little'), sn)]

        if cmd == 0x88:
            return self._on_sys_set(p, sn)
        if cmd == 0x8A:
            return self.log.unlock(p, sn=sn)

        if cmd == 0x8A:
            return self.log.unlock(p, sn=sn)

        if cmd == 0x90:
            if self.external or len(p) != 1:
                return []
            import time
            self.charge_request_ts = time.monotonic()
            return []

        if cmd == 0xB0:
            if not self.external or len(p) != 1:
                return []
            return [(0xB1, bc.pack_test_param(d), sn)]

        if cmd == 0xB2:
            if not self.external or len(p) != 1:
                return []
            if p[0] == 0x01:
                self.log.clear_text()
                return [RawBytesPacket('error log cleared\r\n'.encode('ascii'))]
            return [RawBytesPacket(self.log.read_text())]

        if cmd == 0xB4:
            return self.log.request_all(p, _now(), sn=sn)

        if cmd == 0xB6:
            return self.log.read_slot(p, sn=sn)

        if cmd == 0xB8:
            return self.log.reset(p, _now(), external_bms=self.external, sn=sn)

        if 0xC0 <= cmd <= 0xC8:
            return self.ota.handle(cmd, p, sn, _now())

        if cmd == 0xD0:
            return [] if not self.external else self.sox.handle(p, sn=sn)

        if cmd == 0xD2:
            return [] if not self.external else self.calib.handle(p, _now(), sn=sn)

        if cmd == 0xD4:
            return self.health.handle(p, _now(), sn=sn)

        if cmd == 0xD6:
            return [] if not self.external else self.balance.handle(p, _now(), sn=sn)

        return []

    # ==================================================================
    # BMS V2（0x08 21B / 0x0A 65B / 0x0E 29B / 0x14 52B / 0x18 19+7N / 0xB1 27B）
    # ==================================================================
    def _handle_v2(self, cmd: int, p: bytes, sn: int):
        d = self.device
        if cmd == 0x01:
            return self._on_switch(p, sn)
        if cmd == 0x07:
            if len(p) != 1:
                return []
            if self.external:
                return [(0x08, bl.pack_overview_v2(d), sn)]
            if p[0] in (0x10, 0x11):
                return [(0x08, bc.pack_overview_internal(d, p[0]), sn)]
            if p[0] in (0x00, 0x01, 0x02):
                return [(0x08, bl.pack_overview_v2_legacy_internal(d, p[0]), sn)]
            return []
        if cmd == 0x09:
            if not self.external or not p:
                return []
            return [(0x0A, bl.pack_bms_param_v2(d), sn)]
        if cmd == 0x0D:
            if not self.external or len(p) != 1:
                return []
            return [(0x0E, bc.pack_mppt(d), sn)]
        if cmd == 0x13:
            if not self.external or len(p) != 1:
                return []
            return [(0x14, bc.pack_system(d), sn)]
        if cmd == 0x17:
            if len(p) != 1:
                return []
            if self.slave:
                self._arm_para_push()
                return [(0x18, bl.pack_para_task_v2_slave(d), sn)]
            if d.para_online_num > 11:
                return []
            self._arm_para_push()
            return [(0x18, bc.pack_para_task(d), sn)]
        if cmd == 0x19:
            if self.slave or len(p) != 1 or p[0] > 15:
                return []
            return [(0x1A, bc.pack_para_record(d.para_slots[p[0]]), sn)]
        if cmd == 0x1B:
            if len(p) != 1:
                return []
            return [(0x1C, bc.pack_afe_task(d), sn)]
        if cmd == 0x1D:
            if len(p) != 1:
                return []
            return [(0x1E, bc.pack_afe_regs(d), sn)]
        if cmd == 0x40:
            if self.external:
                if len(p) != 2:
                    return []
                pwr = int.from_bytes(p, 'little')
                if pwr > CHG_PWR_LIMIT_EXTERNAL:
                    return []
                d.mppt_chg_pwr_set = pwr
                return [(0x41, bl.pack_chg_pwr_ext(pwr), sn)]
            if len(p) != 3 or p[0] != 0x00:
                return []
            pwr = int.from_bytes(p[1:3], 'little')
            d.mppt_chg_pwr_set = pwr
            return [(0x41, bl.pack_chg_pwr_int(0x00, pwr), sn)]
        if cmd == 0x44:
            if p[:1] == b'\x00' and len(p) == 1:
                return [(0x45, bl.pack_cali_u16(0), sn)]
            if p[:1] == b'\x01' and len(p) == 8:
                sec, minute, hour, week, day, month, year = p[1:8]
                d.set_rtc(year, week, month, day, hour, minute, sec)
            return []
        if cmd in (0x80, 0x82):
            return self._mem_v2(cmd, p, sn)
        if cmd == 0x84:
            if len(p) != 4:
                return [(0x85, bytes([0xFF]), sn)]
            d.print_mask_app = int.from_bytes(p, 'little')
            return [(0x85, bytes([CommonOpResult.OK]), sn)]
        if cmd == 0x86:
            return [(0x87, int(d.print_mask_app).to_bytes(4, 'little'), sn)]
        if cmd == 0x88:
            return self._on_sys_set(p, sn)
        if cmd == 0x8A:
            return self.log.unlock(p, sn=sn)
        if cmd == 0x90:
            return []
        if cmd == 0xB0:
            if not self.external or len(p) != 1:
                return []
            return [(0xB1, bc.pack_test_param(d, v2_curr_order=True), sn)]
        if cmd == 0xB2:
            if not self.external or len(p) != 1:
                return []
            if p[0] == 0x01:
                self.log.clear_text()
                return [RawBytesPacket(b'error log cleared\r\n')]
            return [RawBytesPacket(self.log.read_text())]
        if cmd == 0xB4:
            return self.log.request_all(p, _now(), sn=sn)
        if cmd == 0xB6:
            return self.log.read_slot(p, sn=sn)
        if cmd == 0xB8:
            return self.log.reset(p, _now(), external_bms=self.external, sn=sn)
        if 0xC0 <= cmd <= 0xC8:
            return self.ota.handle(cmd, p, sn, _now())
        if cmd == 0xD4:
            return self.health.handle(p, _now(), sn=sn)
        return []

    def _mem_v2(self, cmd: int, p: bytes, sn: int):
        if cmd == 0x82:
            return [(0x83, bytes([0x00 if len(p) == 110 else 0xFF]), sn)]
        if len(p) != 3:
            return [(0x81, bytes([0xF6]), sn)]
        module, obj, item = p[0], p[1], p[2]
        if module not in (0x00, 0x02):
            return [(0x81, bytes([0xFE]), sn)]
        data = self.mem.read(0x02, obj, item)
        if data is None:
            return [(0x81, bytes([0xFD]), sn)]
        return [(0x81, bytes([module, obj, item]) + data, sn)]

    # ==================================================================
    # BMS V1（0x08 20B / 0x0A 66B / 0x0E 26B / 0x14 47B / 0x18 24+7N / 0x1C 52B）
    # ==================================================================
    def _handle_v1(self, cmd: int, p: bytes, sn: int):
        d = self.device
        if cmd == 0x01:
            return self._on_switch(p, sn)
        if cmd == 0x07:
            if len(p) != 1:
                return []
            if self.external:
                return [(0x08, bl.pack_overview_v1(d), sn)]
            if p[0] in (0x00, 0x01, 0x02):
                return [(0x08, bl.pack_overview_v1_internal(d, p[0]), sn)]
            return []
        if cmd == 0x09:
            if not self.external or not p:
                return []
            return [(0x0A, bl.pack_bms_param_v1(d), sn)]
        if cmd == 0x0D:
            if not self.external or len(p) != 1:
                return []
            return [(0x0E, bl.pack_mppt_v1(d), sn)]
        if cmd == 0x13:
            if not self.external or len(p) != 1:
                return []
            payload = bl.pack_system_v1_slave(d) if self.slave else bl.pack_system_v1(d)
            return [(0x14, payload, sn)]
        if cmd == 0x17:
            if len(p) != 1:
                return []
            if self.slave:
                self._arm_para_push()
                return [(0x18, bl.pack_para_task_v1_slave(d), sn)]
            if d.para_online_num > 10:
                return []
            self._arm_para_push()
            return [(0x18, bl.pack_para_task_v1(d), sn)]
        if cmd == 0x19:
            if self.slave or len(p) != 1 or p[0] > 14:
                return []
            return [(0x1A, bc.pack_para_record(d.para_slots[p[0]]), sn)]
        if cmd == 0x1B:
            if len(p) != 1:
                return []
            return [(0x1C, bl.pack_afe_task_v1(d), sn)]
        if cmd == 0x1D:
            if len(p) != 1:
                return []
            return [(0x1E, bc.pack_afe_regs(d, v1_bal_be=True), sn)]
        if cmd == 0x40:
            if len(p) != 2:
                return []
            pwr = int.from_bytes(p, 'little')
            if pwr > CHG_PWR_LIMIT_EXTERNAL:
                return []
            d.mppt_chg_pwr_set = pwr
            return [(0x41, bl.pack_chg_pwr_ext(pwr), sn)]
        if cmd == 0x44:
            if p[:1] != b'\x00':
                return []
            return [(0x45, bl.pack_cali_u16(0), sn)]
        if cmd == 0x80:
            return [(0x81, bl.pack_app_mem_param_v1(d), sn)]
        if cmd == 0x8A:
            return [(0x8B, bl.pack_afe_mem_param_v1(d), sn)]
        if cmd == 0x8C:
            return [(0x8D, bl.pack_bms_prot_v1(d), sn)]
        if cmd == 0x84:
            if len(p) != 4:
                return [(0x85, bytes([0xFF]), sn)]
            d.print_mask_app = int.from_bytes(p, 'little')
            return [(0x85, bytes([CommonOpResult.OK]), sn)]
        if cmd == 0x86:
            return [(0x87, int(d.print_mask_app).to_bytes(4, 'little'), sn)]
        if cmd == 0x88:
            return self._on_sys_set(p, sn)
        if cmd == 0x8A:
            return self.log.unlock(p, sn=sn)
        if cmd == 0xB0:
            if not self.external or len(p) != 1:
                return []
            return [(0xB1, bl.pack_test_param_v1(d), sn)]
        if cmd == 0xB2:
            if self.external or len(p) != 2:
                return []
            return [(0xB3, bl.pack_app_info_v1(d, p[1]), sn)]
        if 0xC0 <= cmd <= 0xC8:
            return self.ota.handle(cmd, p, sn, _now())
        return []

    # ==================================================================
    def _on_switch(self, p: bytes, sn: int):
        if len(p) != 2:
            return []
        obj, act = p[0], p[1]
        if act not in (0x00, 0x01):
            return []
        if self.version == 'v1':
            allowed = {0x00, 0x01, 0x02, 0x08} if self.external else {0x00}
        elif self.version == 'v2':
            allowed = {0x00, 0x01, 0x02, 0x08, 0x09} if self.external else {0x00}
        else:
            allowed = {0x00, 0x08, 0x09, 0x0A, 0x0B} if self.external else {0x00}
        if obj not in allowed:
            return []
        # V3 HPPC 标定态下禁止裸控充放 MOS 与限流
        if (self.version == 'v3' and self.external and self.calib.is_active
                and obj in (SwitchObject.LIMIT_CURR, SwitchObject.CHG_MOS, SwitchObject.DSG_MOS)):
            return []
        # BMS V1/V2 外部链路中 0x01/0x02 为充/放 MOS，而非 Host 的 USB/LED
        target = obj
        if self.external and self.version in ('v1', 'v2'):
            if obj == 0x01:
                target = SwitchObject.CHG_MOS
            elif obj == 0x02:
                target = SwitchObject.DSG_MOS
        before = self.device.sys_state if target == SwitchObject.SYSTEM else None
        state = self.device.handle_switch_command(target, act)
        if state < 0:
            return []
        if self.profile.emulate_quirks and not self.external and obj == SwitchObject.SYSTEM:
            if self.version == 'v3' and before != state:
                return []                              # V3 内部：仅无动作时回 0x02
        if self.external and self.version in ('v1', 'v2'):
            resp_val = 1 if (state == 1 if obj == SwitchObject.LIMIT_CURR
                             else state in (DevState.WORK, InOutState.WORK)) else 0
        else:
            resp_val = state & 0xFF
        reply = (0x02, bytes([obj, resp_val]), sn)
        if self.version == 'v1' and self.profile.emulate_quirks and not self.external:
            return [reply, reply]                      # V1 内部：连回 2 帧相同 0x02
        return [reply]

    def _on_chg_pwr(self, p: bytes, sn: int):
        if len(p) != 3 or p[0] != 0x00:
            return []
        pwr = int.from_bytes(p[1:3], 'little')
        if self.external and pwr > CHG_PWR_LIMIT_EXTERNAL:
            return []
        self.device.mppt_chg_pwr_set = pwr
        return [(0x41, bc.pack_chg_pwr_ack(0x00, pwr), sn)]

    def _on_cali(self, p: bytes, sn: int):
        if not p:
            return []
        obj = p[0]
        if obj == CaliObj.CURRENT:
            if len(p) != 1:
                return []
            return [(0x45, bc.pack_cali_ack(0), sn)]
        if obj == CaliObj.TIME:
            if len(p) != 8:
                return []
            sec, minute, hour, week, day, month, year = p[1:8]
            self.device.set_rtc(year, week, month, day, hour, minute, sec)
            return []
        return []

    # ------------------------------------------------------------------
    def _on_mem_read(self, p: bytes, sn: int):
        if len(p) != 3:
            return []
        module, obj, item = p[0], p[1], p[2]
        if module not in (0x00, 0x02):
            return [(0x81, bytes([0xFE]), sn)]           # -2 模块不支持
        data = self.mem.read(0x02, obj, item)
        if data is None:
            return [(0x81, bytes([0xFD]), sn)]           # -3 对象/项目未定义
        return [(0x81, bytes([module, obj, item]) + data, sn)]

    def _on_mem_write(self, p: bytes, sn: int):
        if len(p) < 3:
            return [(0x83, bytes([0xF6]), sn)]           # -10 载荷长度非法
        module, obj, item = p[0], p[1], p[2]
        if module not in (0x00, 0x02):
            return [(0x83, bytes([0xFE]), sn)]
        err = self.mem.write(0x02, obj, item, p[3:])
        return [(0x83, bytes([err & 0xFF]), sn)]

    def _on_print(self, cmd: int, p: bytes, sn: int):
        if cmd == 0x84:
            if len(p) != 5:
                return []
            obj = p[0]
            mask = int.from_bytes(p[1:5], 'little')
            if obj == 0x01:
                return [(0x85, bytes([0xFF]), sn)]       # 已知偏差：BOOT 区未实现
            self.device.print_mask_app = mask
            return [(0x85, bytes([CommonOpResult.OK]), sn)]
        obj = p[0] if p else 0
        if obj == 0x01:
            return [(0x87, bytes([0x01, 0x00, 0x00, 0x00, 0x00]), sn)]
        return [(0x87, bytes([0x00]) + int(self.device.print_mask_app)
                 .to_bytes(4, 'little'), sn)]

    def _on_sys_set(self, p: bytes, sn: int):
        if len(p) != 5:
            return [] if not self.external else [(0x89, bytes([SysSetResult.FAIL]), sn)]
        obj = p[0]
        allowed = (0x00, 0x02) if self.external else (0x02,)
        if obj not in allowed:
            return []
        # V3 HPPC 标定态下禁止裸控充放 MOS 与限流
        if (self.version == 'v3' and self.external and self.calib.is_active
                and obj in (SwitchObject.LIMIT_CURR, SwitchObject.CHG_MOS, SwitchObject.DSG_MOS)):
            return []
        cmd_val = int.from_bytes(p[1:5], 'little')
        if cmd_val == SysSetCmd.NEED_UPGRADE:
            self.ota.enter_boot()
        elif cmd_val == SysSetCmd.INIT_FINISH:
            self.device.init_finish = 0xFFFF
        return [(0x89, bytes([SysSetResult.OK]), sn)]

    # ==================================================================
    def _arm_para_push(self):
        """仅在实装偏差模式下复现固件 0x17 后持续上报 0x18 的行为"""
        if not self.profile.emulate_quirks:
            return
        if self.version == 'v1' and self.slave:
            self.para_push_period = PARA_PUSH_PERIOD_V1_SLAVE
        elif self.version == 'v2':
            self.para_push_period = PARA_PUSH_PERIOD_V2
        self.para_push_next = 0.0

    def _para_payload(self) -> bytes:
        d = self.device
        if self.version == 'v1':
            return bl.pack_para_task_v1_slave(d) if self.slave else bl.pack_para_task_v1(d)
        return bl.pack_para_task_v2_slave(d) if self.slave else bc.pack_para_task(d)

    # ==================================================================
    def poll(self, now: float):
        out = []
        out.extend(self.log.poll(now))
        out.extend(self.ota.poll(now))
        if self.external and self.version == 'v3':
            out.extend(self.sox.poll(now))
        out.extend(self.calib.poll(now))
        out.extend(self.balance.poll(now))
        if self.para_push_period:
            if not self.para_push_next:
                self.para_push_next = now + self.para_push_period
            elif now >= self.para_push_next:
                out.append((0x18, self._para_payload(), 0))
                self.para_push_next = now + self.para_push_period
        return out


def _now() -> float:
    import time
    return time.monotonic()
