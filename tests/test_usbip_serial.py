# -*- coding: utf-8 -*-
"""usbip-win2 + USB/IP CDC-ACM 虚拟串口协议栈与 IOCTL 布局测试"""

import ctypes
import socket
import struct
import time
import unittest

from app.protocol.codec import BaikuFrame
from app.simulator.device import VirtualDeviceState
from app.simulator.engine import BaikuSimulatorEngine
from app.simulator.profile import build_profile
from app.usbip_serial import (
    CMD_SUBMIT, CMD_UNLINK, CdcAcmState, DIR_IN, DIR_OUT, ECONNRESET,
    EP_DATA_IN, EP_DATA_OUT, EP_NOTIFY, IOCTL_PLUGIN_HARDWARE_ONCE,
    IOCTL_PLUGOUT_HARDWARE, OP_REP_DEVLIST, OP_REP_IMPORT, OP_REQ_DEVLIST,
    OP_REQ_IMPORT, PluginHardware, PlugoutHardware, RET_SUBMIT, RET_UNLINK,
    USBIP_VERSION, UsbipCdcServer, config_descriptor, device_descriptor,
    find_bundled_usbip_installer, serial_state_notification,
)


def _setup(rt: int, req: int, value: int, index: int, length: int) -> bytes:
    return struct.pack('<BBHHH', rt, req, value, index, length)


def _recv_exact(sock: socket.socket, n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise EOFError('connection closed')
        buf.extend(chunk)
    return bytes(buf)


class _UsbipTestClient:
    """模拟 usbip-win2 客户端的真实 TCP 协议收发器。"""

    def __init__(self, port: int):
        self.sock = socket.create_connection(('127.0.0.1', port), timeout=3.0)

    def devlist(self) -> bytes:
        self.sock.sendall(struct.pack('>HHI', USBIP_VERSION, OP_REQ_DEVLIST, 0))
        hdr = _recv_exact(self.sock, 12)
        ver, code, status, count = struct.unpack('>HHII', hdr)
        assert (ver, code, status) == (USBIP_VERSION, OP_REP_DEVLIST, 0)
        body = _recv_exact(self.sock, count * (312 + 8))
        return hdr + body

    def import_dev(self, busid: str) -> int:
        raw_bus = busid.encode('ascii').ljust(32, b'\x00')
        self.sock.sendall(struct.pack('>HHI', USBIP_VERSION, OP_REQ_IMPORT, 0) + raw_bus)
        ver, code, status = struct.unpack('>HHI', _recv_exact(self.sock, 8))
        assert (ver, code) == (USBIP_VERSION, OP_REP_IMPORT)
        if status == 0:
            _recv_exact(self.sock, 312)
        return status

    def submit(self, seqnum: int, direction: int, ep: int, length: int,
               setup: bytes = b'\x00' * 8, data: bytes = b''):
        hdr = struct.pack(
            '>IIIIIIIiii',
            CMD_SUBMIT, seqnum, 0x00010001, direction, ep,
            0, length, 0, 0, 0,
        ) + setup
        self.sock.sendall(hdr + data)

    def unlink(self, seqnum: int, victim: int):
        hdr = struct.pack('>IIIIII24x', CMD_UNLINK, seqnum, 0x00010001, 0, 0, victim)
        self.sock.sendall(hdr)

    def recv_ret_submit(self, expect_data: bool = True):
        hdr = _recv_exact(self.sock, 48)
        cmd, seq, _dev, _dir, _ep, status, actual = struct.unpack('>IIIIIii', hdr[:28])
        assert cmd == RET_SUBMIT, f'unexpected cmd={cmd}'
        data = _recv_exact(self.sock, actual) if (expect_data and actual > 0) else b''
        return seq, status, actual, data

    def recv_ret_unlink(self):
        hdr = _recv_exact(self.sock, 48)
        cmd, seq, _dev, _dir, _ep, status = struct.unpack('>IIIIIi', hdr[:24])
        assert cmd == RET_UNLINK, f'unexpected cmd={cmd}'
        return seq, status

    def close(self):
        self.sock.close()


class TestCdcDescriptorsAndControl(unittest.TestCase):
    def test_descriptor_chain_consistent(self):
        dev = device_descriptor()
        self.assertEqual(len(dev), 18)
        self.assertEqual(dev[4], 0xEF)

        cfg = config_descriptor()
        self.assertEqual(len(cfg), 75)
        self.assertEqual(struct.unpack_from('<H', cfg, 2)[0], len(cfg))
        pos = 0
        while pos < len(cfg):
            self.assertGreater(cfg[pos], 0)
            pos += cfg[pos]
        self.assertEqual(pos, len(cfg))

    def test_enumeration_and_cdc_requests(self):
        cdc = CdcAcmState('BAIKU0001')
        self.assertEqual(len(cdc.control(_setup(0x80, 6, 0x0100, 0, 64))), 18)
        self.assertEqual(len(cdc.control(_setup(0x80, 6, 0x0200, 0, 9))), 9)
        self.assertEqual(len(cdc.control(_setup(0x80, 6, 0x0200, 0, 255))), 75)
        sn = cdc.control(_setup(0x80, 6, 0x0303, 0x0409, 255))
        self.assertEqual(sn[0], len(sn))
        self.assertIsNone(cdc.control(_setup(0x80, 6, 0x0600, 0, 10)))

        cdc.control(_setup(0x00, 9, 1, 0, 0))
        self.assertTrue(cdc.configured)

        coding = struct.pack('<IBBB', 115200, 0, 0, 8)
        self.assertEqual(cdc.control(_setup(0x21, 0x20, 0, 0, 7), coding), b'')
        self.assertEqual(cdc.control(_setup(0xA1, 0x21, 0, 0, 7)), coding)

        cdc.control(_setup(0x21, 0x22, 0x03, 0, 0))
        self.assertTrue(cdc.dtr and cdc.rts)
        self.assertEqual(len(serial_state_notification(True, True)), 10)
        self.assertEqual(serial_state_notification(True, True)[8], 0x03)


class TestVhciIoctlLayout(unittest.TestCase):
    def test_struct_sizes_and_offsets_match_usbip_win2(self):
        self.assertEqual(ctypes.sizeof(PluginHardware), 1124)
        self.assertEqual(PluginHardware.port.offset, 4)
        self.assertEqual(PluginHardware.host.offset, 76)
        self.assertEqual(PluginHardware.serial.offset, 1104)
        self.assertEqual(PluginHardware.wsk_events.offset, 1120)
        self.assertEqual(ctypes.sizeof(PlugoutHardware), 8)
        self.assertEqual(IOCTL_PLUGIN_HARDWARE_ONCE, 0x0022E018)
        self.assertEqual(IOCTL_PLUGOUT_HARDWARE, 0x0022E004)

    def test_bundled_installer_detected(self):
        installer = find_bundled_usbip_installer()
        self.assertIsNotNone(installer)
        self.assertTrue(installer.exists())


class TestUsbipCdcServerRoundtrip(unittest.TestCase):
    def setUp(self):
        self.events = []
        self.server = UsbipCdcServer(on_event=self.events.append)

    def tearDown(self):
        self.server.close()

    def test_devlist_and_exclusive_import(self):
        c1 = _UsbipTestClient(self.server.port)
        try:
            listing = c1.devlist()
            self.assertIn(b'1-1', listing)
        finally:
            c1.close()

        c2 = _UsbipTestClient(self.server.port)
        c3 = _UsbipTestClient(self.server.port)
        try:
            self.assertEqual(c2.import_dev('1-1'), 0)
            self.assertEqual(c3.import_dev('1-1'), 1)
        finally:
            c2.close()
            c3.close()

    def test_full_baiku_frame_roundtrip_and_unlink_recovery(self):
        client = _UsbipTestClient(self.server.port)
        try:
            self.assertEqual(client.import_dev('1-1'), 0)

            # 1. SET_CONFIGURATION
            client.submit(1, DIR_OUT, 0, 0, _setup(0x00, 9, 1, 0, 0))
            self.assertEqual(client.recv_ret_submit(expect_data=False)[:3], (1, 0, 0))

            # 2. 开启 Interrupt IN 通知管道（收到 DCD/DSR 就绪）
            client.submit(2, DIR_IN, EP_NOTIFY, 16)
            seq, status, actual, note = client.recv_ret_submit()
            self.assertEqual((seq, status, actual), (2, 0, 10))
            self.assertEqual(note[8], 0x03)
            self.assertTrue(self.server.port_open)

            # 3. 模拟上位机向 COM 口写入一帧百酷 0x07 查询并经引擎应答 0x08
            eng = BaikuSimulatorEngine(build_profile('host', 'v2'), VirtualDeviceState())
            req_bytes = BaikuFrame(0x20, 0x07, 0, b'\x00').encode()
            client.submit(3, DIR_OUT, EP_DATA_OUT, len(req_bytes), data=req_bytes)
            self.assertEqual(client.recv_ret_submit(expect_data=False)[:3],
                             (3, 0, len(req_bytes)))

            rx = self.server.read(256, timeout=0.5)
            self.assertEqual(rx, req_bytes)
            replies = eng.process_incoming_bytes(rx)
            self.assertEqual(len(replies), 1)
            self.server.write(replies[0])

            client.submit(4, DIR_IN, EP_DATA_IN, 4096)
            seq, status, actual, got = client.recv_ret_submit()
            self.assertEqual((seq, status, actual), (4, 0, len(replies[0])))
            self.assertEqual(got, replies[0])

            # 4. 验证“取消与完成交叉”：对刚完成的 seq=4 发 UNLINK，数据自动重传给下一次读取
            client.submit(5, DIR_IN, EP_NOTIFY, 16)  # 保持 notify 活跃，模拟暂停而非关闭
            client.unlink(6, 4)
            self.assertEqual(client.recv_ret_unlink(), (6, 0))
            client.submit(7, DIR_IN, EP_DATA_IN, 4096)
            seq, status, actual, resent = client.recv_ret_submit()
            self.assertEqual((seq, status, actual), (7, 0, len(replies[0])))
            self.assertEqual(resent, replies[0])

            # 5. 关闭端口：取消 notify 管道，port_open 复位为 False
            client.unlink(8, 5)
            self.assertEqual(client.recv_ret_unlink(), (8, ECONNRESET))
            self.assertFalse(self.server.port_open)
            self.assertIn('上位机已打开虚拟串口', self.events)
            self.assertIn('上位机已关闭虚拟串口', self.events)
        finally:
            client.close()


if __name__ == '__main__':
    unittest.main()
