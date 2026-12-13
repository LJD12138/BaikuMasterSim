# -*- coding: utf-8 -*-
"""
ota_manager.py - 固件升级状态机（0xC0~0xC8，V1 / V1.1 双版本）

对齐 03_固件升级与调试 §1~§2：
  0xC2(proto,total) -> 0xC3 回显，并立即追加一帧 0xC4 请求首包
  0xC5(sn,data)     -> V1: 0xC6 SN=0x00；V1.1: 0xC6 SN=期望下一包
                       重复帧(SN==expect-1) 跳过写入；乱序 -> 0xC8 取消
  0xC7(0B/1B)       -> 不回复，校验包数 >=10 后回到工作态
  0xC8(0B/1B)       -> 取消升级
V1.1 下 2s 无新包主动重催 0xC6(expect)。

Reply 统一为 (cmd, payload, sn)，由引擎按 Profile 填入 ADDR。
"""

from __future__ import annotations

import struct

from ..protocol.common import DevState, UpgradeProto, u16

OTA_IDLE = 0
OTA_BOOT_WAIT_PROTO = 1
OTA_RECEIVING = 2

RESEND_TIMEOUT_S = 2.0
PROGRESS_REPORT_S = 1.0
MIN_PACKET_COUNT = 10


class OtaManager:
    def __init__(self, device, profile):
        self.device = device
        self.profile = profile
        self.state = OTA_IDLE
        self.proto = UpgradeProto.NONE
        self.total_packs = 0
        self.received_packs = 0
        self.received_bytes = 0
        self.expect_sn = 1
        self.last_packet_ts = 0.0
        self.last_progress_ts = 0.0
        # 异常注入（供测试上位机容错）
        self.inject_nak_at_packet = 0
        self.drop_ack_once = False

    # ------------------------------------------------------------------
    @property
    def is_v11(self) -> bool:
        return self.profile.ota_ver == 'v1.1'

    def progress(self):
        return self.received_packs, self.total_packs, self.received_bytes

    def _set_dev_state(self, state: int):
        self.device.sys_state = state
        if self.profile.device == 'bms':
            self.device.bms_state = state
        elif self.profile.device == 'mppt':
            self.device.mppt_state = state

    def enter_boot(self):
        """0x88(0xAAAAAAAA) 后进入 BOOT，等待 0xC2 协商"""
        self.state = OTA_BOOT_WAIT_PROTO
        self._set_dev_state(DevState.OTA)
        self.received_packs = 0
        self.received_bytes = 0
        self.expect_sn = 1

    def exit_boot(self):
        """0x88(0x88888888) 后恢复工作态并清空升级上下文"""
        self._reset()

    def _reset(self):
        self.state = OTA_IDLE
        self.proto = UpgradeProto.NONE
        self.total_packs = 0
        self.received_packs = 0
        self.received_bytes = 0
        self.expect_sn = 1
        self.last_progress_ts = 0.0
        self._set_dev_state(DevState.WORK)

    def _ack_next(self):
        sn = self.expect_sn if self.is_v11 else 0x00
        return [(0xC6, b'', sn)]

    # ------------------------------------------------------------------
    def handle(self, cmd: int, payload: bytes, sn: int, now: float):
        if cmd == 0xC0:                      # Host 正在升级（内部链路）
            return [(0xC1, b'', 0)]

        if cmd == 0xC2:
            if (self.profile.device == 'bms' and self.profile.version == 'v3'
                    and self.profile.emulate_quirks and self.state != OTA_BOOT_WAIT_PROTO):
                return [(0xC3, b'', 0)]               # V3 非升级态：空载荷 0xC3
            if len(payload) < 3:
                return []
            self.proto = payload[0]
            self.total_packs = int.from_bytes(payload[1:3], 'little')
            self.received_packs = 0
            self.received_bytes = 0
            self.expect_sn = 1
            self.state = OTA_RECEIVING
            self._set_dev_state(DevState.OTA)
            self.last_packet_ts = now
            self.last_progress_ts = now
            # 0xC3 回显后立即追加 0xC4 请求首包（驱动 Console 发首包）
            return [(0xC3, bytes(payload[:3]), 0), (0xC4, b'', 0)]

        if cmd == 0xC5:
            return self._on_data(sn, payload, now)

        if cmd == 0xC7:                      # 发送完成：兼容 0B / 1B(0x00)，不回复
            if self.state == OTA_RECEIVING and self.received_packs < MIN_PACKET_COUNT:
                self._reset()
                return []
            self._reset()
            return []

        if cmd == 0xC8:                      # 取消
            self._reset()
            return []

        return []

    def _on_data(self, sn: int, data: bytes, now: float):
        if self.state != OTA_RECEIVING:
            self.state = OTA_RECEIVING
            self._set_dev_state(DevState.OTA)
            self.last_progress_ts = now

        if self.inject_nak_at_packet and self.received_packs + 1 == self.inject_nak_at_packet:
            self.inject_nak_at_packet = 0
            return [(0xC4, b'', 0)]

        if sn == self.expect_sn:
            self.received_packs += 1
            self.received_bytes += len(data)
            self.expect_sn = (self.expect_sn + 1) & 0xFF
            self.last_packet_ts = now
            if self.drop_ack_once:
                self.drop_ack_once = False
                return []
            return self._ack_next()

        if self.is_v11 and sn == ((self.expect_sn - 1) & 0xFF):
            # 重复帧：跳过写入，仅回当前期望 SN 完成重同步
            self.last_packet_ts = now
            return self._ack_next()

        # 真正乱序：取消升级
        self._reset()
        return [(0xC8, b'', 0)]

    # ------------------------------------------------------------------
    def poll(self, now: float):
        """V1.1 2s 超时重催 0xC6(expect)；BMS 内部链路升级中每 1s 上报 0xC9 进度"""
        if self.state != OTA_RECEIVING:
            return []
        out = []
        if (self.profile.device == 'bms' and self.profile.is_internal
                and now - self.last_progress_ts >= PROGRESS_REPORT_S):
            self.last_progress_ts = now
            out.append((0xC9, struct.pack('<HH', u16(self.received_packs),
                                          u16(self.total_packs)), 0))
        if self.is_v11 and self.last_packet_ts and now - self.last_packet_ts >= RESEND_TIMEOUT_S:
            self.last_packet_ts = now
            out.extend(self._ack_next())
        return out
