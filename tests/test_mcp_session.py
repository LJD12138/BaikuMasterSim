# -*- coding: utf-8 -*-
"""MCP / AI 操控会话测试：直连引擎收发、状态、故障、记忆参数、诊断与 stdio 协议"""

import json
import os
import subprocess
import sys
import unittest

from app.mcp_server import TOOL_SPECS, McpServer
from app.protocol.codec import BaikuFrame
from app.simulator.device import VirtualDeviceState
from app.simulator.profile import build_profile
from app.simulator.session import SimulatorSession

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def make_session(profile=None):
    session = SimulatorSession(profile or build_profile('host', 'v2'),
                               VirtualDeviceState())
    session.device.auto_tick_enabled = False
    return session


class TestSessionCommand(unittest.TestCase):
    def setUp(self):
        self.session = make_session()

    def tearDown(self):
        self.session.stop()

    def test_host_v2_overview_roundtrip(self):
        result = self.session.send_command(0x07, b'\x00')
        self.assertEqual(result['tx']['addr'], 0x20)
        self.assertEqual(len(result['replies']), 1)
        reply = result['replies'][0]
        self.assertEqual(reply['cmd'], 0x08)
        self.assertEqual(len(bytes.fromhex(reply['payload_hex'])), 14)
        self.assertTrue(reply['summary'])

    def test_send_raw_frame(self):
        frame = BaikuFrame(0x20, 0x07, 0, b'\x00').encode()
        result = self.session.send_raw(frame)
        self.assertEqual(result['replies'][0]['cmd'], 0x08)

    def test_switch_profile_to_bms_v3(self):
        self.session.set_profile(build_profile('bms', 'v3'))
        result = self.session.send_command(0x07, b'\x00')
        self.assertEqual(result['tx']['addr'], 0x10)
        self.assertEqual(result['replies'][0]['cmd'], 0x08)
        self.assertEqual(len(bytes.fromhex(result['replies'][0]['payload_hex'])), 21)

    def test_unsupported_profile_rejected(self):
        with self.assertRaises(ValueError):
            self.session.set_profile(build_profile('host', 'v3'))

    def test_heartbeat_has_no_reply(self):
        result = self.session.send_command(0x00, b'')
        self.assertEqual(result['replies'], [])

    def test_log_captures_request_and_reply(self):
        self.session.send_command(0x07, b'\x00')
        log = self.session.get_log(10)
        directions = [e['direction'] for e in log['entries']]
        self.assertIn('RX', directions)
        self.assertIn('TX', directions)

    def test_all_profiles_discharge_and_subzero_telemetry(self):
        from app.simulator.profile import preset_profiles
        for desc, prof in preset_profiles():
            session = make_session(prof)
            try:
                d = session.device
                d.apply_preset_scenario('discharge_1500w')
                d.bat_temp_max = -5
                d.bat_temp_min = -15
                d.mos_temp_c = -10
                d.board_temp_c = -8
                d.sys_temp_max = -5
                d.sys_temp_min = -15
                d.sys_temp_board = -10
                d.cell_temps_c = [-12, -10, -8]
                d.set_para_online(2)
                for slot in d.para_slots:
                    slot.curr = -1200
                    slot.temp_max = -5
                    slot.temp_min = -15
                res = session.run_demo()
                self.assertGreater(res['count'], 0, desc)
            finally:
                session.stop()

    def test_tcp_session_concurrent_status_and_stop(self):
        session = make_session()
        try:
            st = session.start(build_profile('host', 'v2'), transport='tcp',
                               tcp_bind='127.0.0.1:0')
            self.assertTrue(st['transport']['running'])
            reply = session.send_command(0x07, b'\x00')
            self.assertEqual(reply['replies'][0]['cmd'], 0x08)
            stopped = session.stop()
            self.assertTrue(stopped['stopped'])
        finally:
            session.stop()

    def test_tick_bounds_cell_ripple_and_preserves_pv_volt(self):
        d = self.session.device
        d.auto_tick_enabled = True
        d.pv_volt = 800
        base_cells = list(d.cell_volts_mv)
        for _ in range(40):
            d.last_tick_time -= 1.0
            d.tick()
        self.assertTrue(795 <= d.pv_volt <= 805)
        for cur, base in zip(d.cell_volts_mv, base_cells):
            self.assertLessEqual(abs(cur - base), 3)


class TestSessionState(unittest.TestCase):
    def setUp(self):
        self.session = make_session()

    def tearDown(self):
        self.session.stop()

    def test_set_soc_and_cell_volts(self):
        result = self.session.set_device_params({
            'soc': 50, 'cell_volts_mv': [3300] * 16,
        })
        self.assertEqual(result['errors'], [])
        state = self.session.get_device_state('all')
        self.assertEqual(state['battery']['soc'], 50)
        self.assertEqual(state['battery']['bat_volt'], 5280)
        self.assertEqual(state['cells']['max_mv'], 3300)

    def test_set_device_params_rejects_unknown_and_bad_type(self):
        result = self.session.set_device_params({'not_a_field': 1, 'soc': 'high'})
        self.assertEqual(len(result['errors']), 2)
        self.assertEqual(result['applied'], {})

    def test_set_para_online(self):
        self.session.set_device_params({'para_online_num': 3})
        para = self.session.get_device_state('para')
        self.assertEqual(para['online_num'], 3)
        self.assertEqual(len(para['slots']), 3)

    def test_switch_toggle(self):
        result = self.session.set_switch('system', 'off')
        self.assertEqual(result['state'], 3)
        self.assertEqual(self.session.get_device_state('states')['sys_state'], 3)
        self.session.set_switch('system', 'on')
        self.assertEqual(self.session.get_device_state('states')['sys_state'], 6)
        self.assertEqual(self.session.set_switch('limit_curr', 'toggle')['state'], 0)
        self.assertEqual(self.session.set_switch('limit_curr', 'toggle')['state'], 1)

    def test_apply_scenario(self):
        result = self.session.apply_scenario('discharge_1500w')
        self.assertLess(result['overview']['bat_curr_a'], 0)
        self.assertEqual(result['power']['pv_pwr'], 0)

    def test_inject_and_clear_fault(self):
        result = self.session.inject_fault('cell_ov')
        self.assertTrue(result['faults']['bms_ext_err_u32'] & 0x00020000)
        cleared = self.session.inject_fault('clear_all')
        self.assertEqual(cleared['faults']['bms_ext_err_u32'], 0)
        self.assertEqual(cleared['faults']['active_bms_faults'], [])


class TestSessionMemory(unittest.TestCase):
    def setUp(self):
        self.session = make_session()

    def tearDown(self):
        self.session.stop()

    def test_host_local_read_write(self):
        read = self.session.read_memory_param(0x01, 0x00, 0x00)
        self.assertEqual(read['length'], 8)
        write = self.session.write_memory_param(0x01, 0x00, 0x00, bytes(8))
        self.assertEqual(write['result_name'], 'OK')

    def test_write_length_mismatch(self):
        write = self.session.write_memory_param(0x01, 0x00, 0x00, bytes(7))
        self.assertEqual(write['result'], -4)
        self.assertEqual(write['result_name'], 'LEN_MISMATCH')

    def test_host_bms_module_passthrough(self):
        read = self.session.read_memory_param(0x02, 0x00, 0x01)
        self.assertGreater(read['length'], 0)
        params = self.session.list_memory_params()
        modules = {item['module'] for item in params['items']}
        self.assertEqual(modules, {0x01, 0x02})


class TestSessionDiagnostics(unittest.TestCase):
    def test_push_plot_on_mppt(self):
        session = make_session(build_profile('mppt', 'v1'))
        try:
            result = session.diagnostics('push_plot')
            self.assertEqual(len(result['frames']), 1)
            self.assertEqual(result['frames'][0]['cmd'], 0xEE)
        finally:
            session.stop()

    def test_log_actions(self):
        session = make_session()
        try:
            before = session.engine.log.used_slots()
            result = session.diagnostics('log_append', rec_type=1)
            self.assertEqual(result['detail']['used_slots'], before + 1)
            session.diagnostics('log_bad_crc')
            self.assertTrue(session.engine.log.bad_crc_slots)
        finally:
            session.stop()

    def test_ota_enter_boot(self):
        session = make_session()
        try:
            result = session.diagnostics('ota_enter_boot')
            self.assertIn('progress', result['detail'])
        finally:
            session.stop()


class TestMcpProtocol(unittest.TestCase):
    def setUp(self):
        self.server = McpServer(make_session())

    def tearDown(self):
        self.server.session.stop()

    def _call(self, request_id, method, params=None):
        return self.server.handle_request({
            'jsonrpc': '2.0', 'id': request_id, 'method': method,
            'params': params or {},
        })

    def test_initialize(self):
        response = self._call(1, 'initialize', {'protocolVersion': '2025-03-26'})
        result = response['result']
        self.assertEqual(result['protocolVersion'], '2025-03-26')
        self.assertEqual(result['serverInfo']['name'], 'baiku-master-sim')
        self.assertIn('tools', result['capabilities'])

    def test_tools_list(self):
        response = self._call(2, 'tools/list')
        tools = response['result']['tools']
        self.assertEqual(len(tools), len(TOOL_SPECS))
        names = {tool['name'] for tool in tools}
        self.assertIn('start_simulator', names)
        self.assertIn('write_memory_param', names)
        self.assertIn('diagnostics', names)

    def test_tools_call_send_command(self):
        response = self._call(3, 'tools/call', {
            'name': 'send_command',
            'arguments': {'cmd': '0x07', 'payload_hex': '00'},
        })
        self.assertFalse(response['result']['isError'])
        data = json.loads(response['result']['content'][0]['text'])
        self.assertEqual(data['replies'][0]['cmd'], 0x08)

    def test_tools_call_unknown(self):
        response = self._call(4, 'tools/call', {'name': 'nope', 'arguments': {}})
        self.assertTrue(response['result']['isError'])

    def test_tools_call_invalid_hex(self):
        response = self._call(5, 'tools/call', {
            'name': 'send_raw', 'arguments': {'hex': 'ZZ'},
        })
        self.assertTrue(response['result']['isError'])

    def test_resources(self):
        listing = self._call(6, 'resources/list')['result']['resources']
        uris = {item['uri'] for item in listing}
        self.assertEqual(uris, {'baiku://profiles', 'baiku://state', 'baiku://logs'})
        content = self._call(7, 'resources/read', {'uri': 'baiku://profiles'})
        data = json.loads(content['result']['contents'][0]['text'])
        self.assertGreater(data['count'], 0)

    def test_notification_and_ping(self):
        self.assertIsNone(self.server.handle_request({
            'jsonrpc': '2.0', 'method': 'notifications/initialized',
        }))
        self.assertEqual(self._call(8, 'ping')['result'], {})

    def test_unknown_method(self):
        response = self._call(9, 'unknown/method')
        self.assertEqual(response['error']['code'], -32601)


class TestMcpStdio(unittest.TestCase):
    def test_stdio_initialize_and_tools_list(self):
        lines = [
            {'jsonrpc': '2.0', 'id': 1, 'method': 'initialize',
             'params': {'protocolVersion': '2025-03-26'}},
            {'jsonrpc': '2.0', 'id': 2, 'method': 'tools/list'},
        ]
        payload = '\n'.join(json.dumps(line) for line in lines) + '\n'
        proc = subprocess.run(
            [sys.executable, os.path.join(ROOT, 'main.py'), '--mcp'],
            input=payload, capture_output=True, text=True, encoding='utf-8',
            cwd=ROOT, timeout=30,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        responses = [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
        self.assertEqual(len(responses), 2)
        self.assertEqual(responses[0]['result']['serverInfo']['name'],
                         'baiku-master-sim')
        self.assertEqual(len(responses[1]['result']['tools']), len(TOOL_SPECS))


if __name__ == '__main__':
    unittest.main()
