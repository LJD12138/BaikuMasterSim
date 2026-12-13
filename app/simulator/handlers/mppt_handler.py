# -*- coding: utf-8 -*-
"""
mppt_handler.py - MPPT V1 指令分发

MPPT 外部链路请求与应答均为 ADDR=0xEF；0x17/0x1D 固件未实现（Console 仅发送），
0x84 在实装偏差模式下接受 Console 的 4 字节（缺对象字节）载荷。
0xEE 为主动上报（4×float 算法追踪），由 poll() 按 500ms 推送。
"""

from __future__ import annotations

import time
from typing import List

from ...protocol.codec import BaikuFrame
from ...protocol.common import CommonOpResult, InOutState, KEY_LOG_OP, SysSetCmd, SysSetResult
from ...protocol import mppt_codec as mc

PLOT_PERIOD_S = 0.5
CHG_PWR_MAX_W = 800
SWITCH_OBJS = {0x01, 0x02, 0x08}


class MpptHandler:
    def __init__(self, device, profile, ota=None):
        self.device = device
        self.profile = profile
        self.ota = ota
        self.last_plot_ts = 0.0
        self.plot_count = 0

    @property
    def quirks(self) -> bool:
        return self.profile.emulate_quirks

    # ==================================================================
    def handle(self, frame: BaikuFrame) -> List[tuple]:
        cmd, p, sn = frame.cmd, frame.payload, frame.sn
        d = self.device

        if cmd == 0x00:
            return []

        if cmd == 0x01:
            return self._on_switch(p, sn)

        if cmd == 0x07:
            return [(0x08, mc.pack_overview(d), sn)]

        if cmd == 0x09:
            return [(0x0A, mc.pack_battery(d), sn)]

        if cmd == 0x0D:
            return [(0x0E, mc.pack_mppt_io(d), sn)]

        if cmd == 0x13:
            return [(0x14, mc.pack_system(d), sn)]

        if cmd in (0x17, 0x1D):
            return []                          # 固件未实现，Console 仅发送

        if cmd == 0x40:
            if len(p) != 2:
                return []
            pwr = int.from_bytes(p[:2], 'little')
            if pwr > CHG_PWR_MAX_W:
                return []
            d.mppt_chg_pwr_set = pwr
            return [(0x41, mc.pack_chg_pwr(pwr), sn)]

        if cmd == 0x80:
            if len(p) != 1:
                return []
            return [(0x81, mc.pack_version_info(d), sn)]

        if cmd == 0x84:
            if len(p) == 5:
                obj = p[0]
                mask = int.from_bytes(p[1:5], 'little')
            elif len(p) == 4 and self.quirks:
                obj, mask = 0x00, int.from_bytes(p[:4], 'little')
            else:
                return []
            if obj == 0x00:
                d.print_mask_app = mask
            elif obj == 0x01:
                d.print_mask_boot = mask
            else:
                return []
            return [(0x85, bytes([CommonOpResult.OK]), sn)]

        if cmd == 0x86:
            obj = p[0] if p else 0
            if obj not in (0x00, 0x01):
                return []
            mask = d.print_mask_app if obj == 0x00 else d.print_mask_boot
            return [(0x87, mc.pack_print_ack(obj, mask), sn)]

        if cmd == 0x88:
            if len(p) != 5:
                return [(0x89, bytes([SysSetResult.FAIL]), sn)]
            obj = p[0]
            if obj not in (0x00, 0x03):
                return []
            cmd_val = int.from_bytes(p[1:5], 'little')
            if cmd_val == SysSetCmd.NEED_UPGRADE and self.ota is not None:
                self.ota.enter_boot()
            elif cmd_val == SysSetCmd.INIT_FINISH:
                d.init_finish = 0xFFFF
            return [(0x89, bytes([SysSetResult.OK]), sn)]

        if cmd == 0x8A:
            if len(p) != 1:
                return []
            if p[0] == KEY_LOG_OP or (self.quirks and p[0] == 0x00):
                return [(0x8B, bytes([0x00]), sn)]
            return [(0x8B, bytes([0xFE]), sn)]

        if cmd == 0x8C:
            if len(p) != 1:
                return []
            return [(0x8D, mc.pack_protect_param(d), sn)]

        if cmd == 0xB0:
            if len(p) != 1:
                return []
            return [(0xB1, mc.pack_test_param(d), sn)]

        if 0xC0 <= cmd <= 0xC8 and self.ota is not None:
            return self.ota.handle(cmd, p, sn, _now())

        return []

    # ==================================================================
    def _on_switch(self, p: bytes, sn: int):
        if len(p) != 2:
            return []
        obj, act = p[0], p[1]
        if obj not in SWITCH_OBJS or act not in (0x00, 0x01):
            return []
        on = bool(act)
        if obj == 0x01:
            self.device.chg_mos_state = InOutState.WORK if on else InOutState.OFF
            state = self.device.chg_mos_state
        elif obj == 0x02:
            self.device.dsg_mos_state = InOutState.WORK if on else InOutState.OFF
            state = self.device.dsg_mos_state
        else:
            self.device.limit_curr_on = 1 if on else 0
            state = self.device.limit_curr_on
        return [(0x02, bytes([obj, state & 0xFF]), sn)]

    # ==================================================================
    def poll(self, now: float):
        out = []
        if self.ota is not None:
            out.extend(self.ota.poll(now))
        if not self.profile.mppt_plot_enabled:
            return out
        if now - self.last_plot_ts < PLOT_PERIOD_S:
            return out
        self.last_plot_ts = now
        self.plot_count += 1
        out.append((0xEE, mc.pack_plot(self.device), 0))
        return out


def _now() -> float:
    return time.monotonic()
