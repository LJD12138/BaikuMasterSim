# -*- coding: utf-8 -*-
"""
host_client.py - 上位机协议客户端

通过 TCP 连接模拟器的串口桥，负责组帧、流式解帧、请求/应答匹配与
未请求帧缓存。GUI 上位机与 CLI 上位机共用本客户端。
"""

from __future__ import annotations

import queue
import socket
import threading
import time
from typing import List, Optional

from .protocol.codec import BaikuFrame, BaikuStreamDecoder
from .transport import console_addr


class HostClient:
    def __init__(self, host: str = '127.0.0.1', port: int = 7000,
                 timeout: float = 1.0):
        self.host = host
        self.port = port
        self.timeout = timeout
        self.sock = socket.create_connection((host, port), timeout=timeout)
        self.sock.settimeout(0.02)
        self.decoder = BaikuStreamDecoder(accepted_addrs=None)
        self.rx_queue: queue.Queue = queue.Queue()
        self.pending: List[BaikuFrame] = []
        self._pending_lock = threading.Lock()
        self._stop = threading.Event()
        self._reader = threading.Thread(target=self._read_loop, daemon=True)
        self._reader.start()

    @property
    def connected(self) -> bool:
        return not self._stop.is_set()

    def _read_loop(self):
        while not self._stop.is_set():
            try:
                data = self.sock.recv(4096)
            except socket.timeout:
                continue
            except OSError:
                break
            if not data:
                break
            for frame in self.decoder.feed(data):
                self.rx_queue.put(frame)

    def send(self, cmd: int, payload: bytes = b'', addr: Optional[int] = None,
             sn: int = 0, profile=None) -> BaikuFrame:
        if addr is None:
            if profile is None:
                raise ValueError('send() 需要 addr 或 profile')
            addr = console_addr(profile)
        frame = BaikuFrame(addr, cmd, sn, payload)
        self.sock.sendall(frame.encode())
        return frame

    def wait_for(self, expected_cmd: int, timeout: float = 1.0) -> Optional[BaikuFrame]:
        with self._pending_lock:
            for i, frame in enumerate(self.pending):
                if frame.cmd == expected_cmd:
                    return self.pending.pop(i)
        deadline = time.monotonic() + timeout
        while True:
            remain = deadline - time.monotonic()
            if remain <= 0:
                return None
            try:
                frame = self.rx_queue.get(timeout=min(remain, 0.05))
            except queue.Empty:
                continue
            if frame.cmd == expected_cmd:
                return frame
            with self._pending_lock:
                self.pending.append(frame)

    def request(self, cmd: int, payload: bytes = b'', profile=None,
                addr: Optional[int] = None, expected: Optional[int] = None,
                timeout: Optional[float] = None) -> Optional[BaikuFrame]:
        expected_cmd = cmd + 1 if expected is None else expected
        self.send(cmd, payload, addr=addr, profile=profile)
        return self.wait_for(expected_cmd, self.timeout if timeout is None else timeout)

    def drain(self) -> List[BaikuFrame]:
        with self._pending_lock:
            out = self.pending
            self.pending = []
        while True:
            try:
                out.append(self.rx_queue.get_nowait())
            except queue.Empty:
                break
        return out

    def close(self):
        self._stop.set()
        try:
            self.sock.close()
        except OSError:
            pass
        self._reader.join(timeout=1.0)
