# -*- coding: utf-8 -*-
"""传输层测试：TCP 串口桥真实套接字往返、演示脚本帧生成"""

import socket
import time
import unittest

from app.protocol.codec import BaikuFrame
from app.simulator.device import VirtualDeviceState
from app.simulator.engine import BaikuSimulatorEngine
from app.simulator.profile import build_profile
from app.transport import DemoTransport, TcpTransport, build_demo_frames, parse_endpoint


class TestEndpoint(unittest.TestCase):
    def test_parse_endpoint(self):
        self.assertEqual(parse_endpoint('127.0.0.1:7000'), ('127.0.0.1', 7000))
        with self.assertRaises(ValueError):
            parse_endpoint('127.0.0.1')


class TestTcpTransport(unittest.TestCase):
    def setUp(self):
        self.events = []
        self.transport = TcpTransport('127.0.0.1', 0, on_event=self.events.append)
        self.client = socket.create_connection(('127.0.0.1', self.transport.port), timeout=2)
        deadline = time.time() + 2
        while not self.transport.connected and time.time() < deadline:
            time.sleep(0.01)
        self.assertTrue(self.transport.connected)
        self.eng = BaikuSimulatorEngine(build_profile('host', 'v2'), VirtualDeviceState())
        self.eng.device.auto_tick_enabled = False

    def tearDown(self):
        self.client.close()
        self.transport.close()

    def test_request_reply_roundtrip(self):
        self.client.sendall(BaikuFrame(0x20, 0x07, 0, b'\x00').encode())
        data = b''
        deadline = time.time() + 2
        while len(data) < 6 and time.time() < deadline:
            chunk = self.transport.read(256)
            if chunk:
                data += chunk
        self.assertTrue(data.startswith(b'\xAA\x20\x04\x07'))
        for pkt in self.eng.process_incoming_bytes(data):
            self.transport.write(pkt)
        reply = self.client.recv(256)
        self.assertTrue(reply.startswith(b'\xAA\xEF\x11\x08'))

    def test_reconnect(self):
        self.client.close()
        deadline = time.time() + 2
        while self.transport.connected and time.time() < deadline:
            self.transport.read(256)
            time.sleep(0.01)
        self.assertFalse(self.transport.connected)
        self.client = socket.create_connection(('127.0.0.1', self.transport.port), timeout=2)
        deadline = time.time() + 2
        while not self.transport.connected and time.time() < deadline:
            time.sleep(0.01)
        self.assertTrue(self.transport.connected)


class TestDemoTransport(unittest.TestCase):
    def test_host_v2_frames(self):
        frames = build_demo_frames(build_profile('host', 'v2'))
        self.assertGreater(len(frames), 5)
        self.assertTrue(all(f[1] == 0x20 for f in frames))
        self.assertEqual(frames[0][3], 0x07)

    def test_bms_slave_frames_use_0x11(self):
        frames = build_demo_frames(build_profile('bms', 'v2', role='slave'))
        self.assertTrue(all(f[1] == 0x11 for f in frames))

    def test_demo_read_and_done(self):
        transport = DemoTransport(build_profile('mppt', 'v1'), interval=0, loop=False)
        frames = [transport.read() for _ in range(len(transport.frames))]
        self.assertTrue(all(frames))
        self.assertTrue(transport.done)
        self.assertEqual(transport.read(), b'')
        transport.close()

    def test_demo_loops(self):
        transport = DemoTransport(build_profile('host', 'v1'), interval=0, loop=True)
        count = len(transport.frames)
        first = transport.read()
        for _ in range(count - 1):
            transport.read()
        self.assertEqual(transport.read(), first)
        transport.close()


if __name__ == '__main__':
    unittest.main()
