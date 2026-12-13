# -*- coding: utf-8 -*-
"""
codec.py - 0xAA 流式帧编解码器

帧格式: [HEADER 0xAA][ADDR 1B][LEN 1B][CMD 1B][SN 1B][PAYLOAD N][CHECK 1B]
LEN = CMD(1) + SN(1) + PAYLOAD(N) + CHECK(1) = N + 3, 取值 3~252
CHECK = (~sum(CMD..PAYLOAD) + 1) & 0xFF，多字节整数一律小端

除协议帧外，还支持非协议原始字节流（0xB2 错误日志文本），见 RawBytesPacket。
"""

from __future__ import annotations

import time
from typing import List, Optional, Set, Union

from .common import (
    FRAME_HEADER, FRAME_MIN_LEN_VAL, FRAME_MAX_LEN_VAL, calc_checksum,
)

HALF_PACKET_TIMEOUT_S = 0.5   # 对齐 V1.1 BOOT 的 500ms 半包复位


class BaikuFrame:
    __slots__ = ('addr', 'cmd', 'sn', 'payload')

    def __init__(self, addr: int, cmd: int, sn: int = 0, payload: bytes = b''):
        self.addr = addr
        self.cmd = cmd
        self.sn = sn
        self.payload = payload

    def encode(self) -> bytes:
        body = bytes([self.cmd, self.sn]) + self.payload
        frame_len = len(body) + 1
        if frame_len > FRAME_MAX_LEN_VAL:
            raise ValueError(f'载荷过长（{len(self.payload)}B），上限 {FRAME_MAX_LEN_VAL - 3}B')
        return bytes([FRAME_HEADER, self.addr, frame_len]) + body + bytes([calc_checksum(body)])

    def __repr__(self) -> str:
        return (f"<BaikuFrame ADDR=0x{self.addr:02X} CMD=0x{self.cmd:02X} "
                f"SN={self.sn} Len={len(self.payload)} Data={self.payload.hex().upper()}>")


class RawBytesPacket:
    """非协议原始字节（0xB2 文本日志），原样写入串口"""
    __slots__ = ('data',)

    def __init__(self, data: bytes):
        self.data = data

    def encode(self) -> bytes:
        return self.data

    def __repr__(self) -> str:
        return f"<RawBytes {len(self.data)}B>"


Packet = Union[BaikuFrame, RawBytesPacket]


class BaikuStreamDecoder:
    """
    流式帧解析器：支持粘包、半包、长度非法丢弃与 500ms 半包超时复位。

    accepted_addrs:
        None      -> 通配监听（任何 ADDR 都接受）
        set()     -> 按白名单过滤；广播地址 0x00 恒接受
    """

    def __init__(self, accepted_addrs: Optional[Set[int]] = None,
                 half_packet_timeout: float = HALF_PACKET_TIMEOUT_S):
        self.accepted_addrs = accepted_addrs
        self.half_packet_timeout = half_packet_timeout
        self.buffer = bytearray()
        self._frame_start_ts: Optional[float] = None
        self.resync_count = 0          # 半包超时复位次数（供调试面板观测）

    def set_addrs(self, accepted_addrs: Optional[Set[int]]):
        self.accepted_addrs = accepted_addrs
        self.reset()

    def reset(self):
        self.buffer.clear()
        self._frame_start_ts = None

    def feed(self, data: bytes, now: Optional[float] = None) -> List[BaikuFrame]:
        if now is None:
            now = time.monotonic()
        # 先对旧半包做超时复位，避免把本次刚到的完整新帧一并清空
        if (self.buffer and self._frame_start_ts is not None
                and now - self._frame_start_ts > self.half_packet_timeout):
            self.buffer.clear()
            self._frame_start_ts = None
            self.resync_count += 1
        self.buffer.extend(data)
        frames: List[BaikuFrame] = []

        while True:
            # 1. 对齐帧头
            if not self.buffer:
                break
            if self.buffer[0] != FRAME_HEADER:
                idx = self.buffer.find(FRAME_HEADER)
                if idx < 0:
                    self.buffer.clear()
                    self._frame_start_ts = None
                    break
                del self.buffer[:idx]
                self._frame_start_ts = None
                continue
            if len(self.buffer) < 3:
                if self._frame_start_ts is None:
                    self._frame_start_ts = now
                break

            # 2. 地址过滤
            addr = self.buffer[1]
            if self.accepted_addrs is not None and addr != 0x00 and addr not in self.accepted_addrs:
                del self.buffer[:1]
                self._frame_start_ts = None
                continue

            # 3. 长度边界（入口唯一一次校验）
            frame_len = self.buffer[2]
            if frame_len < FRAME_MIN_LEN_VAL or frame_len > FRAME_MAX_LEN_VAL:
                del self.buffer[:1]
                self._frame_start_ts = None
                continue

            total_len = frame_len + 3
            if len(self.buffer) < total_len:
                if self._frame_start_ts is None:
                    self._frame_start_ts = now
                break

            payload_len = frame_len - 3
            body = bytes(self.buffer[3:5 + payload_len])
            received_chk = self.buffer[5 + payload_len]
            if received_chk != calc_checksum(body):
                del self.buffer[:1]
                self._frame_start_ts = None
                continue

            frames.append(BaikuFrame(addr=addr, cmd=body[0], sn=body[1], payload=body[2:]))
            del self.buffer[:total_len]
            self._frame_start_ts = None

        return frames
