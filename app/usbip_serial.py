# -*- coding: utf-8 -*-
"""
usbip_serial.py - 基于 usbip-win2 + USB CDC-ACM 的单进程 Win11 虚拟串口

架构：
  1. 本模块在本地 127.0.0.1:<随机端口> 启动纯 Python USB/IP v1.1.1 服务端，
     软件模拟一台标准 USB 2.0 CDC-ACM（复合 IAD）串口设备。
  2. 通过 Windows IOCTL 直接通知已安装的微软签名 usbip-win2 虚拟主控器
     （GUID_DEVINTERFACE_USBIP_VHCI）挂载该设备，无需额外调用 usbip.exe。
  3. Windows 自动加载系统自带的微软签名驱动 usbccgp.sys + usbser.sys，
     生成单个真实可用的 COM 口；上位机直接打开该 COM 口即直连模拟器引擎。

参考：
  - USB/IP 协议规范（Linux Documentation/usb/usbip_protocol.rst）
  - usbip-win2 公共 IOCTL 接口（BSD-2-Clause，github.com/vadimgrn/usbip-win2）
"""

from __future__ import annotations

from collections import deque
import ctypes
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path
import socket
import struct
import sys
import threading
import time
from typing import Callable, Deque, List, Optional, Tuple

from .transport import Transport

# ==============================================================================
# USB CDC-ACM 设备描述符与控制传输状态机
# ==============================================================================

VENDOR_ID = 0x1209       # pid.codes 开源社区 VID
PRODUCT_ID = 0xB1C0      # BaikuMasterSim 虚拟串口 PID
BCD_DEVICE = 0x0100

EP_DATA_OUT = 1          # Bulk OUT 0x01（上位机写入 COM 口）
EP_DATA_IN = 2           # Bulk IN  0x82（模拟器发往 COM 口）
EP_NOTIFY = 3            # Interrupt IN 0x83（CDC SERIAL_STATE）
MAX_PACKET = 64

USBIP_VERSION = 0x0111
OP_REQ_DEVLIST = 0x8005
OP_REP_DEVLIST = 0x0005
OP_REQ_IMPORT = 0x8003
OP_REP_IMPORT = 0x0003

CMD_SUBMIT = 0x00000001
CMD_UNLINK = 0x00000002
RET_SUBMIT = 0x00000003
RET_UNLINK = 0x00000004

DIR_OUT = 0
DIR_IN = 1
SPEED_FULL = 2

EPIPE = -32
ECONNRESET = -104

MAX_TRANSFER = 1024 * 1024
BUFFER_LIMIT = 256 * 1024

DEFAULT_SERIAL = 'BAIKU0001'
DEFAULT_BUSID = '1-1'
INSTALLER_DIR = Path(__file__).resolve().parent.parent / 'tools' / 'usbip-win2'


def device_descriptor() -> bytes:
    """18 字节 USB 2.0 复合设备（IAD）描述符。"""
    return struct.pack(
        '<BBHBBBBHHHBBBB',
        18, 0x01,               # bLength, DEVICE
        0x0200,                 # bcdUSB 2.00
        0xEF, 0x02, 0x01,       # Miscellaneous / Common / IAD
        MAX_PACKET,
        VENDOR_ID, PRODUCT_ID, BCD_DEVICE,
        1, 2, 3,                # iManufacturer, iProduct, iSerialNumber
        1,                      # bNumConfigurations
    )


def config_descriptor() -> bytes:
    """75 字节 CDC-ACM 配置描述符（IAD + 通信接口 0 + 数据接口 1）。"""
    body = bytearray([
        # Configuration Header（wTotalLength 后补）
        9, 0x02, 0, 0, 2, 1, 0, 0x80, 50,
        # IAD: 接口 0~1 组成一个 CDC-ACM 功能（触发 Windows 加载 usbser.sys）
        8, 0x0B, 0, 2, 0x02, 0x02, 0x01, 0,
        # Interface 0: CDC Communication (ACM)
        9, 0x04, 0, 0, 1, 0x02, 0x02, 0x01, 0,
        5, 0x24, 0x00, 0x10, 0x01,             # Header Functional (CDC 1.10)
        5, 0x24, 0x01, 0x00, 0x01,             # Call Management (data if 1)
        4, 0x24, 0x02, 0x02,                   # ACM (LineCoding + ControlLineState)
        5, 0x24, 0x06, 0x00, 0x01,             # Union (master 0, slave 1)
        7, 0x05, 0x80 | EP_NOTIFY, 0x03, 16, 0, 16,
        # Interface 1: CDC Data
        9, 0x04, 1, 0, 2, 0x0A, 0x00, 0x00, 0,
        7, 0x05, EP_DATA_OUT, 0x02, MAX_PACKET, 0, 0,
        7, 0x05, 0x80 | EP_DATA_IN, 0x02, MAX_PACKET, 0, 0,
    ])
    struct.pack_into('<H', body, 2, len(body))
    return bytes(body)


def string_descriptor(text: str) -> bytes:
    raw = text.encode('utf-16-le')
    return bytes([len(raw) + 2, 0x03]) + raw


def serial_state_notification(dcd: bool, dsr: bool) -> bytes:
    bits = (1 if dcd else 0) | ((1 if dsr else 0) << 1)
    return struct.pack('<BBHHHH', 0xA1, 0x20, 0, 0, 2, bits)


@dataclass
class LineCoding:
    baud_rate: int = 115200
    stop_bits: int = 0
    parity: int = 0
    data_bits: int = 8

    def to_bytes(self) -> bytes:
        return struct.pack('<IBBB', self.baud_rate, self.stop_bits,
                           self.parity, self.data_bits)

    @classmethod
    def from_bytes(cls, data: bytes) -> Optional['LineCoding']:
        if len(data) < 7:
            return None
        baud, stop, parity, bits = struct.unpack('<IBBB', data[:7])
        return cls(baud, stop, parity, bits)


class CdcAcmState:
    """单台虚拟 USB CDC-ACM 设备的控制管道（EP0）状态机。"""

    def __init__(self, serial_number: str = DEFAULT_SERIAL):
        self.serial_number = serial_number
        self.line = LineCoding()
        self.dtr = False
        self.rts = False
        self.configured = False

    def control(self, setup: bytes, out_data: bytes = b'') -> Optional[bytes]:
        """处理 8 字节 SETUP 包与可选 OUT 数据；返回 None 表示 STALL。"""
        req_type, req, value, _index, length = struct.unpack('<BBHHH', setup)

        def clip(data: bytes) -> bytes:
            return data[:length]

        # GET_DESCRIPTOR
        if (req_type, req) == (0x80, 0x06):
            desc_type = value >> 8
            desc_idx = value & 0xFF
            if desc_type == 0x01:
                return clip(device_descriptor())
            if desc_type == 0x02:
                return clip(config_descriptor())
            if desc_type == 0x03:
                if desc_idx == 0:
                    return clip(bytes([4, 0x03, 0x09, 0x04]))  # English (US)
                if desc_idx == 1:
                    return clip(string_descriptor('BaikuMasterSim'))
                if desc_idx == 2:
                    return clip(string_descriptor('Baiku Virtual Serial Port'))
                if desc_idx == 3:
                    return clip(string_descriptor(self.serial_number))
            return None

        # GET_STATUS
        if req_type in (0x80, 0x81, 0x82) and req == 0x00:
            return clip(b'\x00\x00')
        # GET_CONFIGURATION
        if (req_type, req) == (0x80, 0x08):
            return clip(bytes([1 if self.configured else 0]))
        # SET_CONFIGURATION
        if (req_type, req) == (0x00, 0x09):
            self.configured = (value != 0)
            return b''
        # SET_ADDRESS / CLEAR_FEATURE / SET_FEATURE / SET_INTERFACE
        if ((req_type, req) == (0x00, 0x05)
                or (req_type in (0x00, 0x01, 0x02) and req in (0x01, 0x03))
                or (req_type, req) == (0x01, 0x0B)):
            return b''
        # GET_INTERFACE
        if (req_type, req) == (0x81, 0x0A):
            return clip(b'\x00')

        # CDC SET_LINE_CODING
        if (req_type, req) == (0x21, 0x20):
            parsed = LineCoding.from_bytes(out_data)
            if parsed is None:
                return None
            self.line = parsed
            return b''
        # CDC GET_LINE_CODING
        if (req_type, req) == (0xA1, 0x21):
            return clip(self.line.to_bytes())
        # CDC SET_CONTROL_LINE_STATE
        if (req_type, req) == (0x21, 0x22):
            self.dtr = bool(value & 0x01)
            self.rts = bool(value & 0x02)
            return b''
        # CDC SEND_BREAK
        if (req_type, req) == (0x21, 0x23):
            return b''
        return None


# ==============================================================================
# USB/IP v1.1.1 线协议编解码
# ==============================================================================

def _pad_ascii(text: str, size: int) -> bytes:
    raw = text.encode('ascii', 'ignore')[:size - 1]
    return raw + b'\x00' * (size - len(raw))


def encode_device_record(busid: str = DEFAULT_BUSID, busnum: int = 1, devnum: int = 1) -> bytes:
    """312 字节 struct usbip_usb_device。"""
    path = f'/sys/devices/baikusim/{busid}'
    return (
        _pad_ascii(path, 256)
        + _pad_ascii(busid, 32)
        + struct.pack(
            '>IIIHHHBBBBBB',
            busnum, devnum, SPEED_FULL,
            VENDOR_ID, PRODUCT_ID, BCD_DEVICE,
            0xEF, 0x02, 0x01,     # class, subclass, protocol
            1, 1, 2,              # config_val, num_configs, num_interfaces
        )
    )


def encode_devlist(busid: str = DEFAULT_BUSID) -> bytes:
    head = struct.pack('>HHI', USBIP_VERSION, OP_REP_DEVLIST, 0)
    dev = encode_device_record(busid)
    ifaces = bytes([0x02, 0x02, 0x01, 0x00, 0x0A, 0x00, 0x00, 0x00])
    return head + struct.pack('>I', 1) + dev + ifaces


def encode_import(ok: bool, busid: str = DEFAULT_BUSID) -> bytes:
    if not ok:
        return struct.pack('>HHI', USBIP_VERSION, OP_REP_IMPORT, 1)
    return struct.pack('>HHI', USBIP_VERSION, OP_REP_IMPORT, 0) + encode_device_record(busid)


def encode_ret_submit(seqnum: int, status: int, data: bytes, actual_length: int) -> bytes:
    return struct.pack(
        '>IIIIIiiiii8x',
        RET_SUBMIT, seqnum, 0, 0, 0,
        status, actual_length, 0, 0, 0,
    ) + data


def encode_ret_unlink(seqnum: int, status: int) -> bytes:
    return struct.pack('>IIIIIi24x', RET_UNLINK, seqnum, 0, 0, 0, status)


def _recv_exact(sock: socket.socket, n: int) -> Optional[bytes]:
    buf = bytearray()
    while len(buf) < n:
        try:
            chunk = sock.recv(n - len(buf))
        except socket.timeout:
            return b'' if not buf else None
        except OSError:
            return None
        if not chunk:
            return None
        buf.extend(chunk)
    return bytes(buf)


# ==============================================================================
# USB/IP 虚拟 CDC-ACM 服务端
# ==============================================================================

class UsbipCdcServer:
    """在 127.0.0.1 导出 1 台虚拟 USB 串口设备的 USB/IP v1.1.1 服务端。"""

    def __init__(self, serial_number: str = DEFAULT_SERIAL, busid: str = DEFAULT_BUSID,
                 on_event: Optional[Callable[[str], None]] = None):
        self.serial_number = serial_number
        self.busid = busid
        self.on_event = on_event or (lambda _m: None)

        self._lock = threading.Lock()
        self._rx_cond = threading.Condition(self._lock)
        self._stop = threading.Event()

        self.cdc = CdcAcmState(serial_number)
        self._conn: Optional[socket.socket] = None
        self._from_host = bytearray()
        self._to_host = bytearray()
        self._pending_in: Deque[Tuple[int, int]] = deque()
        self._pending_notify: Deque[Tuple[int, int]] = deque()
        self._pending_out: Deque[Tuple[int, int]] = deque()
        self._notified: Optional[int] = None
        self._port_open = False
        self._notify_active = False
        self._last_in: Optional[Tuple[int, bytes]] = None
        self._last_notify: Optional[int] = None

        self._server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._server.bind(('127.0.0.1', 0))
        self.port: int = self._server.getsockname()[1]
        self._server.listen(4)
        self._server.settimeout(0.2)

        self._accept_thread = threading.Thread(target=self._accept_loop, daemon=True)
        self._accept_thread.start()

    @property
    def attached(self) -> bool:
        with self._lock:
            return self._conn is not None

    @property
    def port_open(self) -> bool:
        with self._lock:
            return self._port_open

    # ------------------------------------------------------------------
    def _accept_loop(self):
        while not self._stop.is_set():
            try:
                conn, _addr = self._server.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            threading.Thread(target=self._serve_client, args=(conn,), daemon=True).start()

    def _serve_client(self, conn: socket.socket):
        try:
            conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            conn.settimeout(5.0)
            hdr = _recv_exact(conn, 8)
            if not hdr or len(hdr) < 8:
                conn.close()
                return
            _ver, code, _status = struct.unpack('>HHI', hdr)
            if code == OP_REQ_DEVLIST:
                conn.sendall(encode_devlist(self.busid))
                conn.close()
                return
            if code != OP_REQ_IMPORT:
                conn.close()
                return
            raw_bus = _recv_exact(conn, 32)
            if not raw_bus or len(raw_bus) < 32:
                conn.close()
                return
            req_busid = raw_bus.split(b'\x00', 1)[0].decode('ascii', 'ignore')
            with self._lock:
                if req_busid != self.busid or self._conn is not None:
                    conn.sendall(encode_import(False))
                    conn.close()
                    return
                self._conn = conn
                self._reset_session_locked()
            conn.sendall(encode_import(True, self.busid))
            conn.settimeout(None)
            self._urb_loop(conn)
        except OSError:
            pass
        finally:
            self._detach_conn(conn)

    def _reset_session_locked(self):
        self.cdc = CdcAcmState(self.serial_number)
        self._from_host.clear()
        self._to_host.clear()
        self._pending_in.clear()
        self._pending_notify.clear()
        self._pending_out.clear()
        self._notified = None
        self._port_open = False
        self._notify_active = False
        self._last_in = None
        self._last_notify = None

    def _detach_conn(self, conn: socket.socket):
        try:
            conn.close()
        except OSError:
            pass
        with self._lock:
            if self._conn is conn:
                self._conn = None
                self._reset_session_locked()
                self._rx_cond.notify_all()

    def _urb_loop(self, conn: socket.socket):
        while not self._stop.is_set():
            hdr = _recv_exact(conn, 48)
            if not hdr or len(hdr) < 48:
                break
            cmd, seqnum, _devid, direction, ep = struct.unpack('>IIIII', hdr[:20])
            if cmd == CMD_SUBMIT:
                _flags, length, _start, packets, _interval = struct.unpack('>IIiii', hdr[20:40])
                setup = hdr[40:48]
                if length > MAX_TRANSFER:
                    break
                data = b''
                if direction == DIR_OUT and length > 0:
                    data = _recv_exact(conn, length)
                    if data is None or len(data) < length:
                        break
                if packets > 0:
                    skip = _recv_exact(conn, packets * 16)
                    if skip is None:
                        break
                self._on_submit(seqnum, direction, ep, length, setup, data)
            elif cmd == CMD_UNLINK:
                (victim,) = struct.unpack('>I', hdr[20:24])
                self._on_unlink(seqnum, victim)
            else:
                break

    # ------------------------------------------------------------------
    def _send_locked(self, payload: bytes):
        conn = self._conn
        if conn is None:
            return
        try:
            conn.sendall(payload)
        except OSError:
            self._conn = None
            try:
                conn.close()
            except OSError:
                pass

    def _on_submit(self, seqnum: int, direction: int, ep: int,
                   length: int, setup: bytes, data: bytes):
        opened_now = False
        with self._lock:
            if ep == 0:
                reply = self.cdc.control(setup, data)
                if reply is None:
                    self._send_locked(encode_ret_submit(seqnum, EPIPE, b'', 0))
                elif direction == DIR_IN:
                    self._send_locked(encode_ret_submit(seqnum, 0, reply, len(reply)))
                else:
                    self._send_locked(encode_ret_submit(seqnum, 0, b'', len(data)))
                self._flush_notify_locked()
            elif ep == EP_DATA_OUT and direction == DIR_OUT:
                self._from_host.extend(data)
                self._rx_cond.notify_all()
                if not self._pending_out and len(self._from_host) <= BUFFER_LIMIT:
                    self._send_locked(encode_ret_submit(seqnum, 0, b'', len(data)))
                else:
                    self._pending_out.append((seqnum, len(data)))
            elif ep == EP_DATA_IN and direction == DIR_IN:
                if not self._port_open:
                    self._port_open = True
                    opened_now = True
                self._pending_in.append((seqnum, length))
                self._flush_in_locked()
            elif ep == EP_NOTIFY and direction == DIR_IN:
                if not self._port_open:
                    self._port_open = True
                    opened_now = True
                self._notify_active = True
                self._pending_notify.append((seqnum, length))
                self._flush_notify_locked()
            else:
                self._send_locked(encode_ret_submit(seqnum, EPIPE, b'', 0))
        if opened_now:
            self.on_event('上位机已打开虚拟串口')

    def _on_unlink(self, seqnum: int, victim: int):
        closed_now = False
        with self._lock:
            # 处理“取消与完成交叉”：若刚发出的 Bulk IN 被内核丢弃，则重新放回队列头
            crossed_read = self._last_in is not None and self._last_in[0] == victim
            if crossed_read:
                _, resend = self._last_in
                self._last_in = None
                self._to_host = bytearray(resend) + self._to_host

            cancels_read = crossed_read or any(s == victim for s, _ in self._pending_in)
            cancels_notify = (self._last_notify == victim
                              or any(s == victim for s, _ in self._pending_notify))

            removed = False
            for idx, (s, n) in enumerate(self._pending_out):
                if s == victim:
                    later = sum(l for _, l in list(self._pending_out)[idx + 1:])
                    end = max(0, len(self._from_host) - later)
                    start = max(0, end - n)
                    del self._from_host[start:end]
                    del self._pending_out[idx]
                    self._release_out_locked()
                    removed = True
                    break

            before = len(self._pending_in) + len(self._pending_notify)
            self._pending_in = deque(q for q in self._pending_in if q[0] != victim)
            self._pending_notify = deque(q for q in self._pending_notify if q[0] != victim)
            if before != len(self._pending_in) + len(self._pending_notify):
                removed = True

            if cancels_notify and not self._pending_notify:
                self._notify_active = False

            if (cancels_read or cancels_notify) and self._port_open and not self._pending_in:
                if not self._notify_active:
                    self._port_open = False
                    self._to_host.clear()
                    self._notified = None
                    closed_now = True

            status = ECONNRESET if removed else 0
            self._send_locked(encode_ret_unlink(seqnum, status))
        if closed_now:
            self.on_event('上位机已关闭虚拟串口')

    def _flush_in_locked(self):
        while self._to_host and self._pending_in:
            seqnum, max_len = self._pending_in.popleft()
            n = min(max_len, len(self._to_host))
            chunk = bytes(self._to_host[:n])
            del self._to_host[:n]
            self._send_locked(encode_ret_submit(seqnum, 0, chunk, n))
            self._last_in = (seqnum, chunk)

    def _flush_notify_locked(self):
        if not self.cdc.configured:
            return
        bits = 0x03  # DCD + DSR 就绪
        if self._notified == bits or not self._pending_notify:
            return
        seqnum, max_len = self._pending_notify.popleft()
        note = serial_state_notification(True, True)[:max_len]
        self._send_locked(encode_ret_submit(seqnum, 0, note, len(note)))
        self._notified = bits
        self._last_notify = seqnum

    def _release_out_locked(self):
        if len(self._from_host) > BUFFER_LIMIT:
            return
        while self._pending_out:
            seqnum, n = self._pending_out.popleft()
            self._send_locked(encode_ret_submit(seqnum, 0, b'', n))

    # ------------------------------------------------------------------
    def read(self, size: int = 256, timeout: float = 0.02) -> bytes:
        with self._rx_cond:
            if not self._from_host:
                self._rx_cond.wait(timeout=timeout)
            if not self._from_host:
                return b''
            data = bytes(self._from_host[:size])
            del self._from_host[:size]
            self._release_out_locked()
            return data

    def write(self, data: bytes) -> None:
        if not data:
            return
        with self._lock:
            if not self._port_open:
                return
            if len(self._to_host) + len(data) > BUFFER_LIMIT:
                # 防止对端长期不读导致内存堆积
                drop = len(self._to_host) + len(data) - BUFFER_LIMIT
                del self._to_host[:drop]
            self._to_host.extend(data)
            self._flush_in_locked()

    def close(self) -> None:
        self._stop.set()
        with self._lock:
            conn = self._conn
            self._conn = None
            self._rx_cond.notify_all()
        if conn is not None:
            try:
                conn.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                conn.close()
            except OSError:
                pass
        try:
            self._server.close()
        except OSError:
            pass
        self._accept_thread.join(timeout=1.0)


# ==============================================================================
# Windows usbip-win2 VHCI IOCTL 客户端（纯 ctypes，无需 usbip.exe）
# ==============================================================================

class _GUID(ctypes.Structure):
    _fields_ = [
        ('Data1', wintypes.DWORD),
        ('Data2', wintypes.WORD),
        ('Data3', wintypes.WORD),
        ('Data4', ctypes.c_ubyte * 8),
    ]


# GUID_DEVINTERFACE_USBIP_VHCI = {B4030C06-DC5F-4FCC-87EB-E5515A0935C0}
GUID_USBIP_VHCI = _GUID(
    0xB4030C06, 0xDC5F, 0x4FCC,
    (ctypes.c_ubyte * 8)(0x87, 0xEB, 0xE5, 0x51, 0x5A, 0x09, 0x35, 0xC0),
)

IOCTL_PLUGOUT_HARDWARE = (0x22 << 16) | (0x3 << 14) | (0x801 << 2)       # 0x0022E004
IOCTL_PLUGIN_HARDWARE_ONCE = (0x22 << 16) | (0x3 << 14) | (0x806 << 2)   # 0x0022E018


class PluginHardware(ctypes.Structure):
    """对应 usbip-win2 include/usbip/vhci.h 的 ioctl::plugin_hardware（1124B）。"""
    _fields_ = [
        ('size', ctypes.c_uint32),
        ('port', ctypes.c_int32),
        ('location_hash', ctypes.c_uint32),
        ('busid', ctypes.c_char * 32),
        ('service', ctypes.c_char * 32),
        ('host', ctypes.c_char * 1025),
        ('_location_pad', ctypes.c_ubyte * 3),
        ('serial', ctypes.c_char * 16),
        ('wsk_events', ctypes.c_uint8),
    ]


class PlugoutHardware(ctypes.Structure):
    """对应 usbip-win2 ioctl::plugout_hardware（8B）。"""
    _fields_ = [
        ('size', ctypes.c_uint32),
        ('port', ctypes.c_int32),
    ]


def _vhci_interface_path() -> Optional[str]:
    if sys.platform != 'win32':
        return None
    cfgmgr32 = ctypes.WinDLL('cfgmgr32')
    cm_present = 0x00000000
    length = wintypes.ULONG(0)
    cr = cfgmgr32.CM_Get_Device_Interface_List_SizeW(
        ctypes.byref(length), ctypes.byref(GUID_USBIP_VHCI), None, cm_present,
    )
    if cr != 0 or length.value <= 1:
        return None
    buf = ctypes.create_unicode_buffer(length.value)
    cr = cfgmgr32.CM_Get_Device_Interface_ListW(
        ctypes.byref(GUID_USBIP_VHCI), None, buf, length.value, cm_present,
    )
    if cr != 0 or not buf.value:
        return None
    return buf.value


def is_usbip_driver_ready() -> bool:
    """检查微软签名的 usbip-win2 虚拟主控器驱动是否已安装并就绪。"""
    return _vhci_interface_path() is not None


def find_bundled_usbip_installer() -> Optional[Path]:
    """查找 tools/usbip-win2/ 下内置的 usbip-win2 官方安装包。"""
    if not INSTALLER_DIR.exists():
        return None
    candidates = sorted(INSTALLER_DIR.glob('USBip-*.exe'))
    if not candidates:
        candidates = sorted(INSTALLER_DIR.glob('*.exe'))
    if not candidates:
        return None
    is_arm = 'arm' in (sys.version.lower())
    for p in candidates:
        name = p.name.lower()
        if is_arm and 'arm64' in name:
            return p
        if not is_arm and 'x64' in name:
            return p
    return candidates[0]


def install_bundled_usbip() -> Path:
    """启动内置 usbip-win2 官方安装程序（UAC 提权），返回安装包路径。"""
    if sys.platform != 'win32':
        raise RuntimeError('usbip-win2 虚拟串口仅支持 Windows')
    installer = find_bundled_usbip_installer()
    if installer is None:
        raise RuntimeError('tools/usbip-win2/ 下未找到 usbip-win2 安装包')
    rc = ctypes.windll.shell32.ShellExecuteW(
        None, 'runas', str(installer), '', str(installer.parent), 1,
    )
    if rc <= 32:
        raise RuntimeError('启动 usbip-win2 安装程序失败（可能取消了管理员授权）')
    return installer


class VhciController:
    """usbip-win2 虚拟主控器设备句柄，用于热插拔虚拟 USB 设备。"""

    def __init__(self):
        path = _vhci_interface_path()
        if not path:
            raise RuntimeError('未检测到运行中的 usbip-win2 虚拟 USB 控制器')
        kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
        kernel32.CreateFileW.restype = wintypes.HANDLE
        generic_rw = 0xC0000000
        share_rw = 0x00000003
        open_existing = 3
        attr_normal = 0x80
        handle = kernel32.CreateFileW(path, generic_rw, share_rw, None,
                                      open_existing, attr_normal, None)
        invalid = wintypes.HANDLE(-1).value
        if handle == invalid or not handle:
            err = ctypes.get_last_error()
            raise OSError(err, f'打开 usbip-win2 控制器失败（错误码 {err}）')
        self._kernel32 = kernel32
        self._handle = handle

    def attach(self, host: str, port: int, busid: str = DEFAULT_BUSID) -> int:
        req = PluginHardware()
        req.size = ctypes.sizeof(PluginHardware)
        req.busid = busid.encode('ascii')
        req.service = str(port).encode('ascii')
        req.host = host.encode('ascii')
        req.wsk_events = 1  # 低延迟事件接收模式，适配串口短帧
        returned = wintypes.DWORD(0)
        ok = self._kernel32.DeviceIoControl(
            self._handle,
            IOCTL_PLUGIN_HARDWARE_ONCE,
            ctypes.byref(req), ctypes.sizeof(req),
            ctypes.byref(req), 8,
            ctypes.byref(returned), None,
        )
        if not ok:
            err = ctypes.get_last_error()
            raise OSError(err, f'挂载虚拟 USB 串口失败（错误码 {err}）')
        if returned.value != 8 or req.port < 1:
            raise RuntimeError('usbip-win2 返回了无效的虚拟集线器端口号')
        return int(req.port)

    def detach(self, hub_port: int) -> None:
        if not self._handle:
            return
        req = PlugoutHardware(size=ctypes.sizeof(PlugoutHardware), port=hub_port)
        returned = wintypes.DWORD(0)
        self._kernel32.DeviceIoControl(
            self._handle, IOCTL_PLUGOUT_HARDWARE,
            ctypes.byref(req), ctypes.sizeof(req),
            None, 0, ctypes.byref(returned), None,
        )

    def close(self) -> None:
        if self._handle:
            self._kernel32.CloseHandle(self._handle)
            self._handle = None


# ==============================================================================
# COM 口发现与 Transport 封装
# ==============================================================================

def _active_serialcomm_ports() -> set:
    if sys.platform != 'win32':
        return set()
    import winreg
    active = set()
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                            r'HARDWARE\DEVICEMAP\SERIALCOMM') as key:
            idx = 0
            while True:
                try:
                    _, val, _ = winreg.EnumValue(key, idx)
                    active.add(str(val).upper())
                    idx += 1
                except OSError:
                    break
    except OSError:
        pass
    return active


def find_virtual_com_port(serial_number: str = DEFAULT_SERIAL) -> Optional[str]:
    """查找 Windows 为本模拟器虚拟 USB 设备分配且当前在线的 COM 口名（零第三方依赖）。"""
    if sys.platform != 'win32':
        return None
    import winreg
    active = _active_serialcomm_ports()
    if not active:
        return None

    vid_pid = f'VID_{VENDOR_ID:04X}&PID_{PRODUCT_ID:04X}'
    candidates = []
    for sub in (f'{vid_pid}&MI_00', vid_pid):
        path = rf'SYSTEM\CurrentControlSet\Enum\USB\{sub}'
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path) as key:
                idx = 0
                while True:
                    try:
                        inst = winreg.EnumKey(key, idx)
                        idx += 1
                    except OSError:
                        break
                    try:
                        with winreg.OpenKey(key, rf'{inst}\Device Parameters') as dp:
                            port_name, _ = winreg.QueryValueEx(dp, 'PortName')
                            pname = str(port_name)
                            if pname.upper() in active:
                                if serial_number.upper() in inst.upper():
                                    return pname
                                candidates.append(pname)
                    except OSError:
                        continue
        except OSError:
            continue
    return candidates[0] if candidates else None


def wait_for_com_port(serial_number: str = DEFAULT_SERIAL,
                      timeout: float = 15.0) -> Optional[str]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        port = find_virtual_com_port(serial_number)
        if port:
            return port
        time.sleep(0.15)
    return None


class UsbipSerialTransport(Transport):
    """
    基于 usbip-win2 的虚拟 USB 串口传输层。

    打开时自动启动本地 USB/IP CDC-ACM 服务端并通过 VHCI 热插拔挂载，
    Windows 原生 usbser.sys 自动生成单个 COMx，上位机直接打开 COMx 通信。
    """

    def __init__(self, serial_number: str = DEFAULT_SERIAL,
                 on_event: Optional[Callable[[str], None]] = None,
                 enum_timeout: float = 15.0):
        if sys.platform != 'win32':
            raise RuntimeError('usbip-win2 虚拟串口仅支持 Windows')
        if not is_usbip_driver_ready():
            raise RuntimeError(
                '未检测到已安装的 usbip-win2 虚拟串口驱动。'
                '请先安装内置驱动（python main.py --install-usbip 或在界面一键安装）'
            )
        self.serial_number = serial_number
        self.on_event = on_event or (lambda _m: None)
        self.server = UsbipCdcServer(serial_number=serial_number, on_event=self.on_event)
        self.vhci: Optional[VhciController] = None
        self.hub_port: Optional[int] = None
        self.com_port: str = ''
        try:
            self.vhci = VhciController()
            self.hub_port = self.vhci.attach('127.0.0.1', self.server.port, self.server.busid)
            com = wait_for_com_port(serial_number, timeout=enum_timeout)
            if not com:
                raise RuntimeError('虚拟 USB 设备已挂载，但等待 Windows 分配 COM 口超时')
            self.com_port = com
            self.on_event(f'虚拟 USB 串口已就绪：{com}（上位机请直接打开 {com}）')
        except Exception:
            self.close()
            raise

    def read(self, size: int = 256) -> bytes:
        return self.server.read(size, timeout=0.02)

    def write(self, data: bytes) -> None:
        self.server.write(data)

    def close(self) -> None:
        if self.vhci is not None:
            if self.hub_port is not None:
                try:
                    self.vhci.detach(self.hub_port)
                except Exception:
                    pass
                self.hub_port = None
            try:
                self.vhci.close()
            except Exception:
                pass
            self.vhci = None
        self.server.close()
