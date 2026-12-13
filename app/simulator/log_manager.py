# -*- coding: utf-8 -*-
"""
log_manager.py - 环形运行日志与文本错误日志（0x8A/0x8B、0xB2、0xB4~0xB9）

RunLogRecord_T 固定 46B（前 44B + CRC16-MODBUS 小端），槽号 = 序号 % 总槽数。
批量读取按 5~10ms 分帧异步下发，末尾追加 0 字节 0xB5 结束帧；
0xB8 重置按配置延时异步回 0xB9（测试模式 0ms，真实联调 3.5s）。
"""

from __future__ import annotations

import struct

from ..protocol.common import (
    LOG_READ_ALL, LOG_TYPE_FAULT, LOG_TYPE_PERIODIC, LogResetResult,
    LogSlotResult, LogUnlockResult, KEY_LOG_OP, calc_crc16_modbus, i16, u16, u32, u8,
)

RECORD_LEN = 46
STREAM_GAP_S = 0.008
RESET_DELAY_TEST_S = 0.0
RESET_DELAY_REAL_S = 3.5
AUTO_APPEND_PERIOD_S = 1.0


def pack_run_log_record(d, seq: int, rec_type: int = LOG_TYPE_PERIODIC) -> bytes:
    body = struct.pack(
        '<IBBBBIHHHHhhhHHHHHfHH',
        u32(seq), u8(rec_type), u8(d.afe_state), u8(d.work_state), u8(d.perm_byte),
        u32(d.bms_ext_err_u32), u16(d.sys_err_code),
        u16(d.cell_max_mv), u16(d.cell_min_mv), u16(d.bat_volt), i16(d.bat_curr),
        i16(d.bat_temp_max), i16(d.bat_temp_min), u16(d.soc),
        u16(d.dsg_empty_min), u16(d.chg_full_min),
        u16(2200), u16(d.mppt_chg_pwr_set + 1000),
        float(d.full_cap_ah), u16(d.cell_max_idx), u16(d.cell_min_idx),
    )
    return body + struct.pack('<H', calc_crc16_modbus(body))


class LogManager:
    def __init__(self, device, profile, real_reset: bool = False):
        self.device = device
        self.profile = profile
        self.slot_count = 1163 if (profile.device == 'bms' and profile.version == 'v2') else 1113
        self.records = []                 # [(seq, bytes46)] 按写入顺序
        self.seq = 0
        self.locked = False
        self.bad_crc_slots = set()
        self.stream_queue = []            # [(send_ts, cmd, payload, sn)]
        self.pending_b9 = None            # (send_ts, result)
        self.reset_in_progress = False
        self.real_reset = real_reset
        self.last_auto_append = 0.0
        self.text_log = [
            '[ERR] 2026-12-12 17:30:01 AFE comm lost, retry 3',
            '[ERR] 2026-12-12 17:30:04 cell 4 OV 3.650V',
            '[ERR] 2026-12-12 17:31:12 DCAC no response, err=0x0002',
        ]
        self._prefill()

    # ------------------------------------------------------------------
    def _prefill(self):
        for _ in range(8):
            self.append_record(LOG_TYPE_PERIODIC)
        self.append_record(LOG_TYPE_FAULT)
        self.locked = True
        self.device.log_lock = True

    def append_record(self, rec_type: int = LOG_TYPE_PERIODIC) -> int:
        rec = pack_run_log_record(self.device, self.seq, rec_type)
        self.records.append((self.seq, rec))
        if len(self.records) > self.slot_count:
            del self.records[0]
        self.seq = (self.seq + 1) & 0xFFFFFFFF
        return self.seq - 1

    def used_slots(self) -> int:
        return len(self.records)

    def latest_slot(self):
        if not self.records:
            return None
        return self.records[-1][0] % self.slot_count

    # ------------------------------------------------------------------
    def unlock(self, payload: bytes, sn: int = 0):
        if len(payload) != 1 or payload[0] != KEY_LOG_OP:
            return [(0x8B, bytes([LogUnlockResult.BAD_KEY]), sn)]
        self.locked = False
        self.device.log_lock = False
        return [(0x8B, bytes([LogUnlockResult.UNLOCKED]), sn)]

    def request_all(self, payload: bytes, now: float, sn: int = 0):
        if len(payload) < 2:
            return []
        count = int.from_bytes(payload[:2], 'little')
        if count == 0:
            records = []
        elif count == LOG_READ_ALL:
            records = self.records
        else:
            records = self.records[-count:]
        ts = now
        for _, rec in records:
            self.stream_queue.append((ts, 0xB5, rec, sn))
            ts += STREAM_GAP_S
        self.stream_queue.append((ts, 0xB5, b'', sn))
        return []

    def read_slot(self, payload: bytes, sn: int = 0):
        if len(payload) < 2:
            return []
        slot = int.from_bytes(payload[:2], 'little')
        if slot >= self.slot_count:
            return [(0xB7, bytes([LogSlotResult.FAIL]) + struct.pack('<H', slot) + b'\x00' * RECORD_LEN, sn)]
        rec = None
        for seq, data in self.records:
            if seq % self.slot_count == slot:
                rec = data
                break
        if rec is None:
            return [(0xB7, bytes([LogSlotResult.EMPTY]) + struct.pack('<H', slot) + b'\x00' * RECORD_LEN, sn)]
        result = LogSlotResult.CRC_ERR if slot in self.bad_crc_slots else LogSlotResult.OK
        return [(0xB7, bytes([result]) + struct.pack('<H', slot) + rec, sn)]

    def reset(self, payload: bytes, now: float, external_bms: bool = False, sn: int = 0):
        if external_bms and (len(payload) != 1 or payload[0] != KEY_LOG_OP):
            return []                     # 外部链路钥匙错误静默
        if len(payload) != 1 or payload[0] != KEY_LOG_OP:
            return [(0xB9, bytes([LogResetResult.NOT_READY]), sn)]
        if self.reset_in_progress:
            return [(0xB9, bytes([LogResetResult.RESETTING]), sn)]
        self.reset_in_progress = True
        delay = RESET_DELAY_REAL_S if self.real_reset else RESET_DELAY_TEST_S
        self.pending_b9 = (now + delay, LogResetResult.OK, sn)
        return []

    def clear_text(self):
        self.text_log.clear()

    def read_text(self) -> bytes:
        if not self.text_log:
            return b'(no error log)\r\n'
        return ('\r\n'.join(self.text_log) + '\r\n').encode('ascii', 'ignore')

    def inject_bad_crc(self, slot: int):
        self.bad_crc_slots.add(slot)

    # ------------------------------------------------------------------
    def poll(self, now: float):
        if now - self.last_auto_append >= AUTO_APPEND_PERIOD_S:
            self.append_record(LOG_TYPE_PERIODIC)      # 运行中按 1Hz 自动追加周期记录
            self.last_auto_append = now
        out = []
        while self.stream_queue and self.stream_queue[0][0] <= now:
            _, cmd, payload, sn = self.stream_queue.pop(0)
            out.append((cmd, payload, sn))
        if self.pending_b9 and self.pending_b9[0] <= now:
            _, result, sn = self.pending_b9
            self.pending_b9 = None
            self.reset_in_progress = False
            self.records.clear()
            self.seq = 0
            self.bad_crc_slots.clear()
            self.append_record(LOG_TYPE_PERIODIC)
            out.append((0xB9, bytes([result]), sn))
        return out

    def has_pending(self) -> bool:
        return bool(self.stream_queue or self.pending_b9)
