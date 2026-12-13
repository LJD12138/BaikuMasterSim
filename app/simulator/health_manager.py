# -*- coding: utf-8 -*-
"""
health_manager.py - 系统健康监控（0xD4 / 0xD5，5 个子命令）

对齐 03_固件升级与调试 §5：2s 后台静默采样，锁存瞬时异常；
裁剪关闭（health_monitor_enabled=False）时对 0xD4 静默不回复。
"""

from __future__ import annotations

import struct
from dataclasses import dataclass, field
from typing import List

from ..protocol.common import HealthAlarmBit, HealthSubCmd, u16, u32, u8

SAMPLE_PERIOD_MS = 2000


@dataclass
class HealthTask:
    num: int
    name: str
    state: int = 2          # 0Run/1Ready/2Block/3Susp/4Del
    prio: int = 3
    stack_min_words: int = 160
    run_time: int = 1200
    flags: int = 0


@dataclass
class HealthQueue:
    name: str
    cur: int = 0
    cap: int = 16
    peak: int = 0
    full_cnt: int = 0
    corrupt_cnt: int = 0


class HealthManager:
    def __init__(self, device, profile):
        self.device = device
        self.profile = profile
        self.enabled = profile.health_monitor_enabled
        self.snap_seq = 0
        self.latch_mask = 0
        self.active_mask = 0
        self.peak_cpu_x10 = 320
        self.last_sample = 0.0
        self.tasks: List[HealthTask] = [
            HealthTask(1, 'SysTask', 2, 4, 210, 8600),
            HealthTask(2, 'BmsTask', 2, 3, 260, 4200),
            HealthTask(3, 'AfeTask', 1, 2, 150, 2600),
            HealthTask(4, 'PrintTask', 2, 2, 320, 900),
            HealthTask(5, 'HostTask', 2, 3, 240, 1800),
            HealthTask(6, 'MpptTask', 2, 2, 180, 700),
            HealthTask(7, 'ParaTask', 2, 2, 200, 400),
            HealthTask(8, 'IdleTask', 1, 0, 96, 38000),
        ]
        self.queues: List[HealthQueue] = [
            HealthQueue('SysQ', 2, 8), HealthQueue('BmsQ', 1, 8),
            HealthQueue('AfeQ', 0, 8), HealthQueue('PrintQ', 0, 16),
        ]

    # ------------------------------------------------------------------
    def inject_alarm(self, mask: int):
        self.active_mask |= mask
        self.latch_mask |= mask & 0x7F

    def clear_alarms(self):
        self.active_mask = 0

    def _tick(self, now: float):
        if now - self.last_sample < SAMPLE_PERIOD_MS / 1000.0:
            return
        self.last_sample = now
        self.snap_seq = (self.snap_seq + 1) & 0xFF
        if self.peak_cpu_x10 < 850:
            self.peak_cpu_x10 = min(850, self.peak_cpu_x10 + 5)

    # ------------------------------------------------------------------
    def handle(self, payload: bytes, now: float, sn: int = 0):
        if not self.enabled:
            return []
        self._tick(now)
        if not payload:
            return self._err(0, -1, sn)
        sub = payload[0]
        if sub == HealthSubCmd.CAP:
            return [(0xD5, self._cap(), sn)]
        if sub == HealthSubCmd.SUMMARY:
            return [(0xD5, self._summary(), sn)]
        if sub == HealthSubCmd.TASKS:
            start = payload[1] if len(payload) >= 2 else 0
            return [(0xD5, self._tasks(start), sn)]
        if sub == HealthSubCmd.QUEUES:
            return [(0xD5, self._queues(), sn)]
        if sub == HealthSubCmd.RESET_LATCH:
            mask = payload[1] if len(payload) >= 2 else 0x03
            if mask & 0x01:
                self.latch_mask = 0
                self.peak_cpu_x10 = 0
            if mask & 0x02:
                for q in self.queues:
                    q.peak, q.full_cnt, q.corrupt_cnt = 0, 0, 0
            return [(0xD5, bytes([sub, 0, mask & 0x03, 0]), sn)]
        return self._err(sub, -2, sn)

    def _err(self, sub: int, code: int, sn: int = 0):
        return [(0xD5, bytes([u8(sub)]) + struct.pack('<b', code), sn)]

    # ------------------------------------------------------------------
    def _cap(self) -> bytes:
        return struct.pack(
            '<BBBBHHHHIIBBBBH',
            0x00, 0, 1, 4, SAMPLE_PERIOD_MS, 32, 64, 256,
            2048, 4096, 60, 85, 24, 10, 0x0007,
        )

    def _alarm_level(self) -> int:
        if self.active_mask & (HealthAlarmBit.STACK_CRIT | HealthAlarmBit.HEAP_CRIT):
            return 2
        if self.active_mask & (HealthAlarmBit.STACK_WARN | HealthAlarmBit.HEAP_WARN |
                               HealthAlarmBit.CPU_HIGH | HealthAlarmBit.QUEUE_FULL |
                               HealthAlarmBit.QUEUE_CORRUPT):
            return 1
        return 0

    def _worst(self):
        worst = min(self.tasks, key=lambda t: t.stack_min_words)
        return worst

    def _summary(self) -> bytes:
        d = self.device
        worst = self._worst()
        total_heap = 32768
        free_heap = 18944
        q_full = sum(q.full_cnt for q in self.queues)
        q_corrupt = sum(q.corrupt_cnt for q in self.queues)
        return struct.pack(
            '<BBIIIIHHHHBBBBHHH16sHH',
            0x01, 0, u32(d.uptime_ms), total_heap, free_heap, 16896,
            315, 402, 322, self.peak_cpu_x10,
            len(self.tasks), len(self.queues), self._alarm_level(), self.snap_seq,
            self.active_mask, self.latch_mask, u16(worst.stack_min_words),
            worst.name.encode('ascii', 'ignore')[:16].ljust(16, b'\x00'),
            u16(q_full), u16(q_corrupt),
        )

    def _tasks(self, start: int) -> bytes:
        total = len(self.tasks)
        if start >= total:
            return struct.pack('<BBBBBB I'.replace(' ', ''), 0x02, 0, self.snap_seq, total, start, 0, 0)
        page = self.tasks[start:start + 9]
        total_run = sum(t.run_time for t in self.tasks)
        out = struct.pack('<BBBBBB I'.replace(' ', ''), 0x02, 0, self.snap_seq,
                          total, start, len(page), u32(total_run))
        for t in page:
            out += struct.pack(
                '<BBBBH I 16s'.replace(' ', ''),
                u8(t.num), u8(t.state), u8(t.prio), u8(t.flags),
                u16(t.stack_min_words), u32(t.run_time),
                t.name.encode('ascii', 'ignore')[:16].ljust(16, b'\x00'),
            )
        return out

    def _queues(self) -> bytes:
        out = struct.pack('<BBBB', 0x03, 0, self.snap_seq, len(self.queues))
        for q in self.queues[:10]:
            out += struct.pack(
                '<8sHHHHH',
                q.name.encode('ascii', 'ignore')[:8].ljust(8, b'\x00'),
                u16(q.cur), u16(q.cap), u16(q.peak), u16(q.full_cnt), u16(q.corrupt_cnt),
            )
        return out
