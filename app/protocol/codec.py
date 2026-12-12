# -*- coding: utf-8 -*-
"""
codec.py - 百酷协议帧编解码器 (V2.0-APP 规范)

帧格式:
  [HEADER 0xAA][ADDR 1B][LEN 1B][CMD 1B][SN 1B][PAYLOAD NB][CHECK 1B]
  LEN = 1(CMD) + 1(SN) + N(PAYLOAD) + 1(CHECK) = N + 3
  CHECK = (~sum(CMD..PAYLOAD) + 1) & 0xFF
  多字节整数一律采用小端模式 (Little-Endian)
"""

from typing import List, Optional

FRAME_HEAD = 0xAA
ADDR_MASTER = 0x20   # 发往百酷主控
ADDR_HOST   = 0xEF   # 发往上位机/迪文屏

def calc_checksum(data: bytes) -> int:
    """计算累加和取反加一 (低8位)"""
    s = sum(data) & 0xFF
    return ((~s) + 1) & 0xFF

class BaikuFrame:
    def __init__(self, addr: int, cmd: int, sn: int = 0, payload: bytes = b''):
        self.addr = addr
        self.cmd = cmd
        self.sn = sn
        self.payload = payload

    def encode(self) -> bytes:
        """组装完整通信数据帧"""
        payload_len = len(self.payload)
        frame_len = payload_len + 3  # CMD(1) + SN(1) + PAYLOAD(N) + CHECK(1)
        body = bytes([self.cmd, self.sn]) + self.payload
        chk = calc_checksum(body)
        return bytes([FRAME_HEAD, self.addr, frame_len]) + body + bytes([chk])

    def __repr__(self) -> str:
        return f"<BaikuFrame ADDR=0x{self.addr:02X} CMD=0x{self.cmd:02X} SN={self.sn} Len={len(self.payload)} Data={self.payload.hex().upper()}>"

class BaikuStreamDecoder:
    """流式帧解析器，支持串口粘包、半包及错误重同步"""
    def __init__(self, target_addr: Optional[int] = ADDR_MASTER):
        self.target_addr = target_addr
        self.buffer = bytearray()

    def feed(self, data: bytes) -> List[BaikuFrame]:
        self.buffer.extend(data)
        frames = []
        while len(self.buffer) >= 6:
            # 1. 寻找帧头 0xAA
            if self.buffer[0] != FRAME_HEAD:
                self.buffer.pop(0)
                continue

            # 2. 检查地址 (通常为 0x20 或广播 0x00)
            addr = self.buffer[1]
            if self.target_addr is not None and addr != self.target_addr and addr != 0x00:
                self.buffer.pop(0)
                continue

            # 3. 检查长度
            frame_len = self.buffer[2]
            total_len = frame_len + 3  # HEAD(1) + ADDR(1) + LEN(1) + frame_len
            if len(self.buffer) < total_len:
                # 半包，等待更多数据
                break

            # 4. 校验和校验
            cmd = self.buffer[3]
            sn = self.buffer[4]
            payload_len = frame_len - 3
            payload = bytes(self.buffer[5: 5 + payload_len])
            received_chk = self.buffer[5 + payload_len]

            body = bytes(self.buffer[3: 5 + payload_len])
            calc_chk = calc_checksum(body)

            if received_chk == calc_chk:
                frames.append(BaikuFrame(addr=addr, cmd=cmd, sn=sn, payload=payload))
                del self.buffer[:total_len]
            else:
                # 校验失败，跳过 1 字节继续找下一个帧头
                self.buffer.pop(0)

        return frames
