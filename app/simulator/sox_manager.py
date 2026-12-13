# -*- coding: utf-8 -*-
"""
sox_manager.py - SOX 调试流（0xD0/0xD1）与主动遥测流（0xD8）

0xD0 控制遥测掩码与启动快照补发；0xD8 按掩码主动推送 7 类遥测：
  0x01 精简摘要 116B / 0x02 显示层 26B / 0x04 事件 28B
  0x05 回放输入 128|192B / 0x06 运行健康 24B / 0x07 快照分片 ≤200B / 0x08 稀疏见证 204B
外层 = InnerHeader(14B) + Data + CRC16-MODBUS(2B)。
"""

from __future__ import annotations

import struct
from typing import List

from ..protocol.bms_codec import pack_sox_frame, pack_ctl_ack
from ..protocol.common import i16, u16, u32, u8

STREAM_MASK_DEFAULT = 0x00FA

TYPE_SUMMARY = 0x01
TYPE_DISPLAY = 0x02
TYPE_EVENT = 0x04
TYPE_REPLAY = 0x05
TYPE_HEALTH = 0x06
TYPE_SNAPSHOT = 0x07
TYPE_WITNESS = 0x08

PERIOD_STEP_S = 0.20          # 算法子步流节流（真实固件按子步推送）
PERIOD_1HZ_S = 1.0
SNAPSHOT_CHUNK = 196
SNAPSHOT_TOTAL = 659


class SoxManager:
    def __init__(self, device, profile):
        self.device = device
        self.profile = profile
        self.mask = STREAM_MASK_DEFAULT
        self.witness_div = 4
        self.seq = {t: 0 for t in (TYPE_SUMMARY, TYPE_DISPLAY, TYPE_EVENT, TYPE_REPLAY,
                                   TYPE_HEALTH, TYPE_SNAPSHOT, TYPE_WITNESS)}
        self.snap_id = 1
        self.pending: List[bytes] = []
        self.last_sent = {t: 0.0 for t in self.seq}
        self.last_step_ts = 0.0
        self.step_count = 0
        self.session_started = False
        self.snap_frags: List[bytes] = []
        self.snap_index = 0
        self.next_frag_ts = 0.0
        self.drop_summary = 0
        self.drop_critical = 0
        self.ring_used = 0
        self.ring_peak = 0

    # ------------------------------------------------------------------
    def handle(self, payload: bytes, sn: int = 0):
        if not payload:
            return [(0xD1, pack_ctl_ack(0xFF, -1, 0), sn)]
        op = payload[0]
        if op == 0x00:                                  # SET_STREAM
            if len(payload) != 4:
                return [(0xD1, pack_ctl_ack(op, -2, self.mask), sn)]
            self.mask = int.from_bytes(payload[1:3], 'little')
            div = payload[3]
            self.witness_div = div if div else 4
            return [(0xD1, pack_ctl_ack(op, 0, self.mask), sn)]
        if op == 0x01:                                  # REQ_BOOT_SNAP
            if len(payload) != 1:
                return [(0xD1, pack_ctl_ack(op, -2, self.snap_id), sn)]
            self.request_snapshot()
            return [(0xD1, pack_ctl_ack(op, 0, self.snap_id), sn)]
        return [(0xD1, pack_ctl_ack(op, -10, 0), sn)]

    # ------------------------------------------------------------------
    def _next_seq(self, uc_type: int) -> int:
        val = self.seq[uc_type]
        self.seq[uc_type] = (val + 1) & 0xFFFF
        return val

    def _wrap(self, uc_type: int, data: bytes, flags: int = 0) -> bytes:
        frame = pack_sox_frame(uc_type, flags, self._next_seq(uc_type),
                               self.device.uptime_ms, self.step_count, data)
        self.ring_used = len(frame)
        self.ring_peak = max(self.ring_peak, self.ring_used)
        return frame

    # ------------------------------------------------------------------
    def emit_event(self, event_id: int, sub: int = 0, cell: int = 0, reason: int = 0,
                   aux: int = 0, p1: int = 0, p2: int = 0,
                   f1: float = 0.0, f2: float = 0.0, f3: float = 0.0):
        data = struct.pack('<BBBBHHIIfff', event_id, sub, cell, reason, aux, 0,
                           p1, p2, f1, f2, f3)
        self.pending.append(self._wrap(TYPE_EVENT, data))

    def request_snapshot(self):
        self.snap_id = (self.snap_id % 0xFFFF) + 1
        body = self._snapshot_body()
        chunks = [body[i:i + SNAPSHOT_CHUNK] for i in range(0, len(body), SNAPSHOT_CHUNK)]
        self.snap_frags = []
        for idx, chunk in enumerate(chunks):
            header = struct.pack('<HBB', self.snap_id, idx, len(chunks))
            flags = 0x02 if idx == len(chunks) - 1 else 0x00
            self.snap_frags.append(self._wrap(TYPE_SNAPSHOT, header + chunk, flags))
        self.snap_index = 0

    def _snapshot_body(self) -> bytes:
        d = self.device
        meta = struct.pack('<BBBBIIIIB3xIfI', 1, 0x07, 16, 3,
                           0x12345678, 0x9ABCDEF0, 0x0F1E2D3C, 0, 0,
                           SNAPSHOT_TOTAL, float(d.full_cap_ah), 0)
        slow = b'\x00' * 348
        fast = b'\x00' * 213
        sox = struct.pack('<11H', 3650, 3450, 10, 2500, 2800, 10, 500, 3400, 300, 2900, 300)
        raw = struct.pack('<h3h16H', i16(d.bat_curr),
                          i16(d.cell_temps_c[0]), i16(d.cell_temps_c[1]),
                          i16(d.cell_temps_c[2]),
                          *[u16(v) for v in d.cell_volts_mv])
        return (meta + slow + fast + sox + raw)[:SNAPSHOT_TOTAL].ljust(SNAPSHOT_TOTAL, b'\x00')

    # ------------------------------------------------------------------
    def _summary_data(self) -> bytes:
        d = self.device
        cells = [u16(v) for v in d.cell_volts_mv]
        return struct.pack(
            '<12f' + 'H' * 16 + 'H' * 16 + 'BBH',
            d.algo_soc_avg / 10000, d.algo_soc_min / 10000, d.algo_soc_max / 10000,
            d.algo_soh / 10000, 0.98, 0.99, 0.012,
            d.bat_curr / 100, d.bat_volt / 100,
            (d.cell_max_mv - d.cell_min_mv) / 1000,
            (d.algo_soc_max - d.algo_soc_min) / 10000, d.soc / 100,
            *[u16(d.cell_soc[i] * 100) for i in range(16)],
            *cells, 16, 0x01, 0x0003,
        )

    def _display_data(self) -> bytes:
        d = self.device
        return struct.pack('<4f3H4B', float(d.soc), float(d.soc),
                           d.full_cap_ah * d.soc / 100, d.full_cap_ah * (100 - d.soc) / 100,
                           u16(d.soc), u16(d.dsg_empty_min), u16(d.chg_full_min),
                           4, ord('A'), 0, 1)

    def _replay_data(self) -> bytes:
        d = self.device
        return struct.pack(
            '<ff' + '16f' + '3f' + '16B' + 'I' + 'ff' + '6B' + 'H' + 'I' + 'f',
            d.bat_curr / 100, d.bat_volt / 100,
            *[v / 1000 for v in d.cell_volts_mv],
            *[float(t) for t in d.cell_temps_c],
            *([0] * 16),
            u32(d.bms_ext_err_u32), 0.2, 0.2,
            u8(d.work_state), u8(d.bat_state), 1, 0, 0, 1,
            u16(self.step_count & 0xFFFF), u32(d.uptime_ms), 0.2,
        )

    def _health_data(self) -> bytes:
        return struct.pack(
            '<8HIBBH', u16(self.ring_used), u16(self.ring_peak),
            u16(self.drop_summary), u16(self.drop_critical), 420, 1800,
            210, 320, u32(self.step_count), 1, 0, u16(self.mask),
        )

    def _witness_data(self) -> bytes:
        d = self.device
        q = b''.join(struct.pack('<q', int(d.full_cap_ah * 36000)) for _ in range(16))
        soc = b''.join(struct.pack('<f', d.cell_soc[i] / 100) for i in range(16))
        return q + soc + struct.pack('<3f', d.algo_soc_avg / 10000,
                                     d.algo_soh / 10000, 0.012)

    # ------------------------------------------------------------------
    def poll(self, now: float) -> List[tuple]:
        out = []
        if self.pending:
            out.extend((0xD8, p, 0) for p in self.pending)
            self.pending.clear()

        if self.snap_index < len(self.snap_frags):
            if now >= self.next_frag_ts:
                out.append((0xD8, self.snap_frags[self.snap_index], 0))
                self.snap_index += 1
                self.next_frag_ts = now + 0.01

        stepped = (now - self.last_step_ts >= PERIOD_STEP_S)
        if stepped:
            self.last_step_ts = now
            self.step_count += 1

        due = []
        if self.mask & (1 << (TYPE_SUMMARY - 1)) and now - self.last_sent[TYPE_SUMMARY] >= PERIOD_STEP_S:
            due.append(TYPE_SUMMARY)
        if self.mask & (1 << (TYPE_DISPLAY - 1)) and now - self.last_sent[TYPE_DISPLAY] >= PERIOD_1HZ_S:
            due.append(TYPE_DISPLAY)
        if self.mask & (1 << (TYPE_REPLAY - 1)) and now - self.last_sent[TYPE_REPLAY] >= PERIOD_STEP_S:
            due.append(TYPE_REPLAY)
        if self.mask & (1 << (TYPE_HEALTH - 1)) and now - self.last_sent[TYPE_HEALTH] >= PERIOD_1HZ_S:
            due.append(TYPE_HEALTH)
        if (stepped and self.mask & (1 << (TYPE_WITNESS - 1)) and
                self.step_count % max(1, self.witness_div) == 0):
            due.append(TYPE_WITNESS)

        builders = {
            TYPE_SUMMARY: self._summary_data,
            TYPE_DISPLAY: self._display_data,
            TYPE_REPLAY: self._replay_data,
            TYPE_HEALTH: self._health_data,
            TYPE_WITNESS: self._witness_data,
        }
        for uc_type in due:
            self.last_sent[uc_type] = now
            out.append((0xD8, self._wrap(uc_type, builders[uc_type]()), 0))
        return out

