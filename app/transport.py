# -*- coding: utf-8 -*-
"""
transport.py - 传输层：真实串口 / 内置 TCP 串口桥 / 演示脚本

SerialTransport：pyserial 打开真实或外部虚拟 COM 口。
TcpTransport   ：模拟器作为 TCP 服务端，Console 侧用 com0com com2tcp 或
                 socat PTY 把 TCP 流转成虚拟串口。
DemoTransport  ：按当前 Profile 生成一串 Console 请求，无需任何串口即可演示。
"""

from __future__ import annotations

import socket
import threading
import time
from typing import Callable, List, Optional, Tuple

from .protocol.codec import BaikuFrame
from .simulator.profile import (
    DEVICE_BMS, DEVICE_HOST, DEVICE_MPPT, LINK_INTERNAL, ROLE_SLAVE,
)


class Transport:
    def read(self, size: int = 256) -> bytes:
        raise NotImplementedError

    def write(self, data: bytes) -> None:
        raise NotImplementedError

    def close(self) -> None:
        raise NotImplementedError


def parse_endpoint(text: str) -> Tuple[str, int]:
    host, _, port = text.rpartition(':')
    if not host or not port:
        raise ValueError('TCP 监听地址应为 host:port，例如 127.0.0.1:7000')
    return host, int(port)


class SerialTransport(Transport):
    def __init__(self, port: str, baud: int, timeout: float = 0.02):
        try:
            import serial
        except ImportError as exc:
            raise RuntimeError('未安装 pyserial，请先执行 pip install -r requirements.txt') from exc
        self.ser = serial.Serial(port, baud, timeout=timeout)

    def read(self, size: int = 256) -> bytes:
        return self.ser.read(size)

    def write(self, data: bytes) -> None:
        self.ser.write(data)

    def close(self) -> None:
        try:
            self.ser.close()
        except Exception:
            pass


class TcpTransport(Transport):
    """单客户端 TCP 服务端；断线后继续等待下一次连接。"""

    def __init__(self, host: str = '127.0.0.1', port: int = 7000,
                 on_event: Optional[Callable[[str], None]] = None):
        self.host = host
        self.port = port
        self.on_event = on_event or (lambda _msg: None)
        self._client: Optional[socket.socket] = None
        self._client_lock = threading.Lock()
        self._stop = threading.Event()
        self._server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._server.bind((host, port))
        self.port = self._server.getsockname()[1]
        self._server.listen(1)
        self._server.settimeout(0.2)
        self._accept_thread = threading.Thread(target=self._accept_loop, daemon=True)
        self._accept_thread.start()

    def _accept_loop(self):
        while not self._stop.is_set():
            try:
                client, addr = self._server.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            with self._client_lock:
                if self._client is not None:
                    try:
                        self._client.close()
                    except OSError:
                        pass
                self._client = client
                client.settimeout(0.02)
            self.on_event(f'Console 已连接 {addr[0]}:{addr[1]}')

    @property
    def connected(self) -> bool:
        return self._client is not None

    def read(self, size: int = 256) -> bytes:
        with self._client_lock:
            client = self._client
        if client is None:
            time.sleep(0.01)
            return b''
        try:
            data = client.recv(size)
        except socket.timeout:
            return b''
        except OSError:
            data = b''
        if data:
            return data
        with self._client_lock:
            if self._client is client:
                self._client = None
                try:
                    client.close()
                except OSError:
                    pass
                self.on_event('Console 连接已断开')
        return b''

    def write(self, data: bytes) -> None:
        with self._client_lock:
            client = self._client
        if client is None:
            return
        try:
            client.sendall(data)
        except OSError:
            pass

    def close(self) -> None:
        self._stop.set()
        with self._client_lock:
            if self._client is not None:
                try:
                    self._client.close()
                except OSError:
                    pass
                self._client = None
        try:
            self._server.close()
        except OSError:
            pass
        self._accept_thread.join(timeout=1.0)


class DemoTransport(Transport):
    """按 Profile 生成 Console 请求；loop=False 时跑完一轮即结束。"""

    def __init__(self, profile, interval: float = 0.35, loop: bool = True,
                 on_event: Optional[Callable[[str], None]] = None):
        self.profile = profile
        self.interval = interval
        self.loop = loop
        self.on_event = on_event or (lambda _msg: None)
        self.frames = build_demo_frames(profile)
        self.index = 0
        self.next_ts = time.monotonic()
        self.done = False
        self.on_event(f'演示脚本已加载，共 {len(self.frames)} 帧')

    def read(self, size: int = 256) -> bytes:
        if not self.frames or (self.done and not self.loop):
            time.sleep(0.01)
            return b''
        now = time.monotonic()
        if now < self.next_ts:
            time.sleep(0.005)
            return b''
        frame = self.frames[self.index % len(self.frames)]
        self.index += 1
        self.next_ts = now + self.interval
        if self.index >= len(self.frames) and not self.loop:
            self.done = True
        return frame

    def write(self, data: bytes) -> None:
        pass

    def close(self) -> None:
        self.done = True


# ==============================================================================
# 演示脚本
# ==============================================================================


def console_addr(profile) -> int:
    """Console/上位机侧发送请求时使用的目标地址"""
    if profile.device == DEVICE_HOST:
        return 0x20 if profile.version in ('v2', 'v2.1') else 0xEF
    if profile.device == DEVICE_MPPT:
        return 0xEF
    if profile.link == LINK_INTERNAL:
        return 0x01 if profile.version == 'v1' else 0x10
    if profile.version == 'v1':
        return 0xEE if profile.role == ROLE_SLAVE else 0xEF
    if profile.version == 'v2':
        return 0x11 if profile.role == ROLE_SLAVE else 0x10
    return 0x10


def build_demo_commands(profile) -> List[Tuple[str, int, bytes]]:
    if profile.device == DEVICE_HOST:
        return _host_cmds(profile)
    if profile.device == DEVICE_BMS:
        return _bms_cmds(profile)
    if profile.device == DEVICE_MPPT:
        return _mppt_cmds(profile)
    return []


def build_demo_frames(profile) -> List[bytes]:
    addr = console_addr(profile)
    return [BaikuFrame(addr, cmd, 0, payload).encode()
            for _label, cmd, payload in build_demo_commands(profile)]


def _host_cmds(profile) -> List[Tuple[str, int, bytes]]:
    if profile.version == 'v1':
        return [('运行概览', 0x07, b'\x00'), ('BMS 参数', 0x09, b'\x00'),
                ('DCAC 参数', 0x0B, b'\x00'), ('MPPT 参数', 0x0D, b'\x00'),
                ('USB 参数', 0x0F, b'\x00'), ('DC 参数', 0x11, b'\x00'),
                ('System 参数', 0x13, b'\x00'), ('Print 掩码', 0x86, b''),
                ('初始化完成', 0x88, bytes([0x01]) + (0x88888888).to_bytes(4, 'little'))]
    if profile.version == 'v1.1':
        return [('运行概览', 0x07, b'\x00'), ('BMS 参数', 0x09, b'\x00'),
                ('DCAC 参数', 0x0B, b'\x00'), ('MPPT 参数', 0x0D, b'\x00'),
                ('USB 参数', 0x0F, b'\x00'), ('DC 参数', 0x11, b'\x00'),
                ('System 参数', 0x13, b'\x00'), ('Print 掩码', 0x86, b'\x00'),
                ('初始化完成', 0x88, bytes([0x01]) + (0x88888888).to_bytes(4, 'little'))]
    cmds = [('运行概览', 0x07, b'\x00'), ('BMS 参数', 0x09, b'\x00'),
            ('DCAC 参数', 0x0B, b'\x00'), ('MPPT 参数', 0x0D, b'\x00'),
            ('USB 参数', 0x0F, b'\x00'), ('DC 参数', 0x11, b'\x00'),
            ('System 参数', 0x13, b'\x00'),
            ('版本串', 0x80, bytes([0x01, 0x00, 0x01])), ('Print 掩码', 0x86, b'\x00')]
    if profile.version == 'v2':
        cmds.extend([('模块状态', 0x03, bytes([0x00, 0x08])),
                     ('时间同步', 0x05, bytes([0x19, 0x01, 0x07, 0x02, 0x10, 0x30, 0x00]))])
    cmds.append(('健康监控', 0xD4, b'\x00'))
    return cmds


def _bms_cmds(profile) -> List[Tuple[str, int, bytes]]:
    if profile.link == LINK_INTERNAL:
        overview = b'\x00' if profile.version == 'v1' else b'\x11'
        return [('系统开关', 0x01, bytes([0x00, 0x01])), ('概览', 0x07, overview),
                ('System 参数', 0x13, b'\x00'), ('并机任务', 0x17, b'\x00'),
                ('AFE 任务', 0x1B, b'\x00'), ('AFE 采集', 0x1D, b'\x00'),
                ('Print 掩码', 0x86, b'\x00')]
    cmds = [('概览', 0x07, b'\x00'), ('BMS 参数', 0x09, b'\x00'),
            ('MPPT 参数', 0x0D, b'\x00'), ('System 参数', 0x13, b'\x00'),
            ('并机任务', 0x17, b'\x00'), ('AFE 任务', 0x1B, b'\x00'),
            ('AFE 采集', 0x1D, b'\x00'), ('测试参数', 0xB0, b'\x00'),
            ('Print 掩码', 0x86, b'\x00')]
    if profile.version == 'v3':
        cmds.insert(2, ('BMS 参数 V2', 0x09, b'\x02'))
        cmds.append(('健康监控', 0xD4, b'\x00'))
    return cmds


def _mppt_cmds(_profile) -> List[Tuple[str, int, bytes]]:
    return [('概览', 0x07, b'\x00'), ('电池参数', 0x09, b'\x00'),
            ('输入输出', 0x0D, b'\x00'), ('System 参数', 0x13, b'\x00'),
            ('版本信息', 0x80, b'\x00'), ('Print 掩码', 0x86, b'\x00'),
            ('保护参数', 0x8C, b'\x00'), ('测试参数', 0xB0, b'\x00')]
