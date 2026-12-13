# -*- coding: utf-8 -*-
"""
bms_advanced.py - HPPC 标定控制（0xD2/0xD3）与电芯均衡调试（0xD6/0xD7）

两个状态机都遵循"先校验后动作、失败带负数错误码"的分册约定：
  0xD2 cResult：-1 空 / -2 长度 / -3 魔数 / -4 状态不允许 / -5 故障或未静置
                -6 模式或步序 / -7 背靠背单边 / -8 MOS 动作越界 / -9 限值无效 / -10 未知
  0xD6 cResult：-1 长度 / -2 子命令 / -3 魔数 / -4 故障或标定 / -5 放电或超温
                -6 模式或超时 / -7 掩码非法 / -8 单体低于 3000mV
"""

from __future__ import annotations

import struct

from ..protocol.common import (
    BMS_BAL_DBG_MAGIC, SOX_DBG_CALIB_MAGIC_HPPC, DevState, i16, u16, u8,
)
from ..protocol.bms_codec import (
    pack_bal_ctrl_ack, pack_bal_error, pack_bal_status, pack_ctl_ack,
)

CALIB_NORMAL = 0
CALIB_STANDBY_OPEN = 1
CALIB_STEP_RUNNING = 2
CALIB_SAFE_LOCKED = 3

KEEPALIVE_TIMEOUT_S = 5.0
COMM_TIMEOUT_S = 10.0
IDLE_CURRENT_LIMIT = 100          # 0.01A，|I| <= 1.00A 才允许进入标定

BAL_AUTO = 0
BAL_SKIP_REST = 1
BAL_MANUAL = 2
BAL_FORCE_OFF = 3
BAL_MAX_CELLS = 8
BAL_CELL_MIN_MV = 3000
BAL_KEEPALIVE_TIMEOUT_S = 30.0


class CalibManager:
    def __init__(self, device, profile, sox=None):
        self.device = device
        self.profile = profile
        self.sox = sox
        self.state = CALIB_NORMAL
        self.stop_reason = 0
        self.step_seq = 0
        self.last_step_seq = 0
        self.keepalive_ts = 0.0
        self.comm_ts = 0.0
        self.step_deadline = 0.0

    @property
    def is_active(self) -> bool:
        return self.state != CALIB_NORMAL

    def refresh_keepalive(self, now: float):
        if self.state in (CALIB_STANDBY_OPEN, CALIB_STEP_RUNNING):
            self.keepalive_ts = now
            self.comm_ts = now

    def _emit_calib_event(self, sub: int, reason: int = 0):
        if self.sox is None:
            return
        if not (self.sox.mask & (1 << 3)):               # TYPE_EVENT = 0x04 -> bit3
            return
        self.sox.emit_event(event_id=0x10, sub=sub, reason=reason, aux=self.step_seq)

    # ------------------------------------------------------------------
    def _info(self) -> int:
        """低字节 CalibState，高字节最近截止原因"""
        return (self.state & 0xFF) | ((self.stop_reason & 0xFF) << 8)

    def _info_keepalive(self) -> int:
        running = 1 if self.state == CALIB_STEP_RUNNING else 0
        return (self.state & 0xFF) | (running << 8)

    def _has_fault(self) -> bool:
        d = self.device
        return bool(d.bms_ext_err_u32 or d.sys_err_code)

    def handle(self, payload: bytes, now: float, sn: int = 0):
        if not payload:
            return [(0xD3, pack_ctl_ack(0xFF, -1, self._info()), sn)]
        op = payload[0]
        self.comm_ts = now

        if op == 0x00:
            if len(payload) != 6:
                return [(0xD3, pack_ctl_ack(op, -2, self._info()), sn)]
            mode = payload[1]
            magic = int.from_bytes(payload[2:6], 'little')
            if magic != SOX_DBG_CALIB_MAGIC_HPPC:
                return [(0xD3, pack_ctl_ack(op, -3, self._info()), sn)]
            if mode not in (0, 1, 2):
                return [(0xD3, pack_ctl_ack(op, -6, self._info()), sn)]
            if mode == 0:
                self.state = CALIB_NORMAL
                self.stop_reason = 0
            else:
                if self.state == CALIB_SAFE_LOCKED:
                    return [(0xD3, pack_ctl_ack(op, -4, self._info()), sn)]
                if self._has_fault() or abs(self.device.bat_curr) > IDLE_CURRENT_LIMIT:
                    return [(0xD3, pack_ctl_ack(op, -5, self._info()), sn)]
                self.state = CALIB_STANDBY_OPEN
                self.keepalive_ts = now
            return [(0xD3, pack_ctl_ack(op, 0, self._info()), sn)]

        if op == 0x01:
            if len(payload) != 23:
                return [(0xD3, pack_ctl_ack(op, -2, self._info()), sn)]
            if self.state not in (CALIB_STANDBY_OPEN, CALIB_STEP_RUNNING):
                return [(0xD3, pack_ctl_ack(op, -4, self._info()), sn)]
            seq = int.from_bytes(payload[1:3], 'little')
            mos = payload[3]
            duration = int.from_bytes(payload[4:8], 'little')
            min_mv = int.from_bytes(payload[12:14], 'little')
            max_mv = int.from_bytes(payload[14:16], 'little')
            min_t = int.from_bytes(payload[16:18], 'little', signed=True)
            max_t = int.from_bytes(payload[18:20], 'little', signed=True)
            if seq == 0 or seq <= self.last_step_seq:
                return [(0xD3, pack_ctl_ack(op, -6, self._info()), sn)]
            if mos > 3:
                return [(0xD3, pack_ctl_ack(op, -8, self._info()), sn)]
            if mos in (2, 3):
                return [(0xD3, pack_ctl_ack(op, -7, self._info()), sn)]
            if duration == 0 or min_mv >= max_mv or min_t >= max_t:
                return [(0xD3, pack_ctl_ack(op, -9, self._info()), sn)]
            self.last_step_seq = seq
            self.step_seq = seq
            self.state = CALIB_STEP_RUNNING
            self.keepalive_ts = now
            self.step_deadline = now + duration / 1000.0
            self._emit_calib_event(sub=1)
            return [(0xD3, pack_ctl_ack(op, 0, u16(seq)), sn)]

        if op == 0x02:
            if len(payload) != 1:
                return [(0xD3, pack_ctl_ack(op, -2, self._info()), sn)]
            self.state = CALIB_STANDBY_OPEN
            self.stop_reason = 8
            self._emit_calib_event(sub=2, reason=8)
            return [(0xD3, pack_ctl_ack(op, 0, self._info()), sn)]

        if op == 0x03:
            if len(payload) != 1:
                return [(0xD3, pack_ctl_ack(op, -2, self._info()), sn)]
            self.keepalive_ts = now
            return [(0xD3, pack_ctl_ack(op, 0, self._info_keepalive()), sn)]

        return [(0xD3, pack_ctl_ack(op, -10, self._info()), sn)]

    # ------------------------------------------------------------------
    def poll(self, now: float):
        if self.state in (CALIB_NORMAL, CALIB_SAFE_LOCKED):
            return []
        if self.state == CALIB_STEP_RUNNING and now >= self.step_deadline:
            self.state = CALIB_STANDBY_OPEN
            self.stop_reason = 1
            self._emit_calib_event(sub=2, reason=1)
            return []
        if now - self.keepalive_ts > KEEPALIVE_TIMEOUT_S:
            self.state = CALIB_SAFE_LOCKED
            self.stop_reason = 9
            self._emit_calib_event(sub=3, reason=9)
        elif now - self.comm_ts > COMM_TIMEOUT_S:
            self.state = CALIB_SAFE_LOCKED
            self.stop_reason = 10
            self._emit_calib_event(sub=3, reason=10)
        return []


class BalanceManager:
    def __init__(self, device, profile, calib=None):
        self.device = device
        self.profile = profile
        self.calib = calib
        self.ctrl_mode = BAL_AUTO
        self.algo_mode = 2
        self.stop_reason = 0
        self.manual_mask = 0
        self.timeout_s = 0
        self.deadline = 0.0
        self.rest_timer = 600
        self.last_status_ts = 0.0

    # ------------------------------------------------------------------
    def _block_mask(self) -> int:
        d = self.device
        mask = 0
        if d.bms_state != DevState.WORK:
            mask |= 1 << 0
        if d.algo_degraded:
            mask |= 1 << 1
        if self.ctrl_mode == BAL_FORCE_OFF:
            mask |= 1 << 12
        if d.bat_temp_max > 45 or d.bat_temp_min < 0:
            mask |= 1 << 7
        if d.board_temp_c > 70:
            mask |= 1 << 8
        if d.bat_curr < -20:
            mask |= 1 << 6
        return mask

    def _snapshot(self) -> dict:
        d = self.device
        if self.ctrl_mode == BAL_FORCE_OFF:
            target = 0
        elif self.ctrl_mode == BAL_MANUAL:
            target = self.manual_mask
        else:
            target = 0xFF00
        active = bin(target).count('1')
        return {
            'sub': 0x00, 'proto': 1, 'ctrl_mode': self.ctrl_mode,
            'algo_mode': self.algo_mode,
            'flags': 0x03 if self.ctrl_mode != BAL_FORCE_OFF else 0x00,
            'active_count': active, 'stop_reason': self.stop_reason,
            'block_mask': self._block_mask(), 'target_mask': target,
            'hw_mask': d.bal_state, 'manual_mask': self.manual_mask,
            'rest_timer': self.rest_timer, 'rest_target': 600,
            'manual_remain': self._remain(),
            'cell_max_mv': d.cell_max_mv, 'cell_min_mv': d.cell_min_mv,
            'board_temp': d.board_temp_c, 'cell_temp_max': d.bat_temp_max,
            'cell_temp_min': d.bat_temp_min, 'pack_curr': d.bat_curr,
            'candidate_mask': target, 'cells': list(d.cell_volts_mv),
            'delta_q': list(d.cell_delta_q),
        }

    def _remain(self) -> int:
        if self.ctrl_mode == BAL_AUTO or self.timeout_s == 0:
            return 0
        return max(0, int(self.deadline - self.last_status_ts)) if self.deadline else self.timeout_s

    def _fault_blocked(self) -> bool:
        d = self.device
        if self.calib is not None and self.calib.is_active:
            return True
        return d.bms_state != DevState.WORK or bool(d.sys_err_code & 0x2080)

    # ------------------------------------------------------------------
    def handle(self, payload: bytes, now: float, sn: int = 0):
        if not self.profile.bal_dbg_enabled:
            return []
        self.last_status_ts = now
        if not payload:
            return [(0xD7, pack_bal_error(0xFF, -1), sn)]
        sub = payload[0]

        if sub == 0x00:
            if len(payload) != 1:
                return [(0xD7, pack_bal_error(0x00, -1), sn)]
            self._expire(now)
            return [(0xD7, pack_bal_status(self._snapshot()), sn)]

        if sub == 0x01:
            if len(payload) != 10:
                return [(0xD7, pack_bal_error(0x01, -1), sn)]
            mode = payload[1]
            magic = int.from_bytes(payload[2:6], 'little')
            mask = int.from_bytes(payload[6:8], 'little')
            timeout = int.from_bytes(payload[8:10], 'little')
            if magic != BMS_BAL_DBG_MAGIC:
                return [(0xD7, pack_bal_error(0x01, -3), sn)]
            if mode > 3 or timeout > 3600:
                return [(0xD7, pack_bal_error(0x01, -6), sn)]
            if self._fault_blocked():
                return [(0xD7, pack_bal_error(0x01, -4), sn)]
            if self.device.bat_curr < -20:
                return [(0xD7, pack_bal_error(0x01, -5), sn)]
            if mode == BAL_MANUAL:
                bits = bin(mask).count('1')
                if mask == 0 or bits > BAL_MAX_CELLS:
                    return [(0xD7, pack_bal_error(0x01, -7), sn)]
                for idx in range(16):
                    if mask & (1 << idx) and self.device.cell_volts_mv[idx] < BAL_CELL_MIN_MV:
                        return [(0xD7, pack_bal_error(0x01, -8), sn)]

            self.ctrl_mode = mode
            self.manual_mask = mask if mode == BAL_MANUAL else 0
            self.timeout_s = 0 if mode == BAL_AUTO else (timeout or 600)
            self.deadline = now + self.timeout_s if self.timeout_s else 0.0
            self.stop_reason = 1 if mode == BAL_AUTO else 0
            applied = 0 if mode == BAL_FORCE_OFF else (
                self.manual_mask if mode == BAL_MANUAL else 0xFF00)
            self.device.bal_state = applied
            return [(0xD7, pack_bal_ctrl_ack(0x01, 0, self.ctrl_mode,
                                             self.stop_reason, applied), sn)]

        return [(0xD7, pack_bal_error(sub, -2), sn)]

    def _expire(self, now: float):
        if self.ctrl_mode == BAL_AUTO:
            return
        deadline_hit = bool(self.deadline and now >= self.deadline)
        keepalive_hit = bool(self.last_status_ts and now - self.last_status_ts >= BAL_KEEPALIVE_TIMEOUT_S)
        if deadline_hit or keepalive_hit:
            self.ctrl_mode = BAL_AUTO
            self.stop_reason = 2
            self.manual_mask = 0
            self.timeout_s = 0
            self.deadline = 0.0
            self.device.bal_state = 0

    def poll(self, now: float):
        self._expire(now)
        return []
