# -*- coding: utf-8 -*-
"""
mcp_server.py - MCP stdio Server（纯标准库，零第三方依赖）

把 SimulatorSession 暴露成 AI 可调用的工具。Trae / Claude Desktop / Cursor
等 MCP 客户端通过 stdio（换行分隔的 JSON-RPC 2.0）调用：

    python main.py --mcp

stdout 只输出协议消息，日志与异常一律写 stderr。
"""

from __future__ import annotations

import json
import os
import sys
import traceback
from typing import Any, Dict, List, Optional

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from app.simulator.profile import build_profile  # noqa: E402
from app.simulator.session import (  # noqa: E402
    DIAG_ACTIONS, FAULT_TYPES, SCENARIOS, SWITCH_OBJECTS, SimulatorSession,
)

SERVER_NAME = 'baiku-master-sim'
SERVER_VERSION = '1.0.0'
DEFAULT_PROTOCOL = '2025-03-26'

INSTRUCTIONS = (
    '百酷设备协议模拟器。先调用 start_simulator 选择设备/版本/链路；'
    'transport=none 时用 send_command 直接注入请求并拿应答，'
    'transport=tcp 时监听 127.0.0.1:7000 供 Console 或内置上位机连接。'
    '故障注入、工况、记忆参数、诊断动作均可在会话中直接调用。'
)


def _tool(name: str, description: str,
          properties: Optional[Dict[str, Any]] = None,
          required: Optional[List[str]] = None) -> Dict[str, Any]:
    return {
        'name': name,
        'description': description,
        'inputSchema': {
            'type': 'object',
            'properties': properties or {},
            'required': required or [],
        },
    }


_PROFILE_PROPS = {
    'device': {'type': 'string', 'enum': ['host', 'bms', 'mppt'],
               'default': 'host', 'description': '设备角色'},
    'version': {'type': 'string', 'default': 'v2',
                'description': 'host: v1/v1.1/v2/v2.1；bms: v1/v2/v3；mppt: v1'},
    'role': {'type': 'string', 'enum': ['master', 'slave'],
             'default': 'master', 'description': 'BMS V1/V2 可切从机'},
    'link': {'type': 'string', 'enum': ['external', 'internal'],
             'default': 'external', 'description': 'BMS 外部/内部链路'},
    'ota_ver': {'type': 'string', 'enum': ['v1', 'v1.1'],
                'default': 'v1.1', 'description': 'OTA 协议版本'},
    'quirks': {'type': 'boolean', 'default': False,
               'description': '复现实装偏差'},
    'mppt_accept_0x30': {'type': 'boolean', 'default': False,
                         'description': 'MPPT 同时接受 ADDR=0x30'},
    'no_mppt_plot': {'type': 'boolean', 'default': False,
                     'description': '关闭 MPPT 0xEE 绘图推送'},
}

_TRANSPORT_PROPS = {
    'transport': {'type': 'string',
                  'enum': ['none', 'tcp', 'serial', 'demo', 'virtual'],
                  'default': 'none',
                  'description': 'none=离线直连；tcp=串口桥服务端；serial=真实串口；demo=自动演示；virtual=托管虚拟串口'},
    'tcp_bind': {'type': 'string', 'default': '127.0.0.1:7000',
                 'description': 'transport=tcp 时的监听地址'},
    'port': {'type': 'string', 'default': 'COM1',
             'description': 'transport=serial 时的串口名'},
    'baud': {'type': 'integer', 'default': 115200,
             'description': 'serial/virtual 波特率'},
    'demo_loop': {'type': 'boolean', 'default': True,
                  'description': 'demo 模式是否循环播放'},
}

TOOL_SPECS: List[Dict[str, Any]] = [
    _tool('list_profiles',
          '列出模拟器支持的全部 设备×版本×角色×链路 组合及收发地址。切换 Profile 前先调用它确认可用组合。'),
    _tool('start_simulator',
          '启动或重配模拟器。transport=none 时纯离线，用 send_command 直接收发；'
          'tcp 会监听 tcp_bind 供 Console/上位机连接；serial/virtual 需要 pyserial 或虚拟串口驱动；'
          'demo 按 Profile 自动循环发请求。',
          dict(_PROFILE_PROPS, **_TRANSPORT_PROPS)),
    _tool('stop_simulator',
          '停止传输线程并关闭串口/TCP/演示链路；引擎与设备状态保留。'),
    _tool('set_profile',
          '只切换 Profile，不改变当前传输方式（demo 模式会自动重启演示脚本）。',
          dict(_PROFILE_PROPS)),
    _tool('get_status',
          '查看当前 Profile、传输连接状态、指令统计、OTA 进度与日志条数。'),
    _tool('send_command',
          '按 CMD + 十六进制载荷直接注入引擎（等价于 Console 发一帧），同步返回应答帧与摘要。'
          'transport=none 时这是主要操控方式；transport 运行时应答只返回给 AI，不写回 Console。',
          {
              'cmd': {'type': ['integer', 'string'],
                      'description': '指令码，如 7 或 "0x07"'},
              'payload_hex': {'type': 'string', 'default': '',
                              'description': '载荷十六进制，如 "00" 或 "01 00 01"'},
              'sn': {'type': 'integer', 'default': 0,
                     'description': '帧序号 0~255'},
              'addr': {'type': ['integer', 'string'],
                       'description': '可选请求地址，默认按 Profile 自动推导'},
          }, ['cmd']),
    _tool('send_raw',
          '发送任意原始字节流（完整帧或半包），返回本次产生的应答。',
          {
              'hex': {'type': 'string',
                      'description': '原始十六进制，如 "AA 20 04 07 00 00 F9"'},
          }, ['hex']),
    _tool('poll_async',
          '取出主动推送帧（0xEE 绘图、0xD8 SOX、OTA 重催、0xB5 日志流）。'
          'transport 运行时后台线程也会消费推送，可能取不到。'),
    _tool('run_demo',
          '按当前 Profile 依次发送内置演示指令并汇总每条应答，用于快速冒烟。'),
    _tool('list_demo_commands',
          '列出当前 Profile 的内置演示指令（标签/CMD/载荷），可作为 send_command 的参考。'),
    _tool('get_device_state',
          '读取虚拟设备状态。section=all 返回全部；也可只看单个分片。',
          {
              'section': {'type': 'string',
                          'enum': ['all', 'overview', 'states', 'battery', 'cells',
                                   'power', 'faults', 'para', 'versions', 'rtc', 'raw'],
                          'default': 'all'},
          }),
    _tool('set_device_params',
          '批量修改设备参数（SOC、电压、电流、温度、功率、单体电压等），只允许白名单字段。'
          'para_online_num 会重排并机槽位；cell_volts_mv 会同步总压。',
          {
              'params': {'type': 'object',
                         'description': '字段名 → 新值，例如 {"soc": 50, "bat_curr": 0}',
                         'additionalProperties': True},
          }, ['params']),
    _tool('set_switch',
          '操作开关对象，action=on/off/toggle（或 0/1/255）。',
          {
              'obj': {'type': ['string', 'integer'],
                      'description': '对象名或编号：' + ' / '.join(SWITCH_OBJECTS)},
              'action': {'type': ['string', 'integer'], 'default': 'toggle',
                         'description': 'on / off / toggle 或 0 / 1 / 255'},
          }, ['obj']),
    _tool('apply_scenario',
          '套用预设工况：discharge_1500w / micro_balance / fast_charge / standby_zero。',
          {
              'name': {'type': 'string', 'enum': list(SCENARIOS)},
          }, ['name']),
    _tool('inject_fault',
          '注入或清除单个故障，会同步错误位图与模块状态。',
          {
              'fault': {'type': 'string', 'enum': list(FAULT_TYPES)},
              'enable': {'type': 'boolean', 'default': True},
          }, ['fault']),
    _tool('clear_faults',
          '清除全部故障并把模块恢复为 WORK。'),
    _tool('list_memory_params',
          '列出当前 Profile 可读写的记忆参数三级地址（模块/对象/项目）、长度与只读属性。'),
    _tool('read_memory_param',
          '按三级地址读取记忆参数，返回十六进制数据。Host Profile 的模块 0x02 自动走内置 BMS 仓库。',
          {
              'module': {'type': ['integer', 'string']},
              'obj': {'type': ['integer', 'string']},
              'item': {'type': ['integer', 'string']},
          }, ['module', 'obj', 'item']),
    _tool('write_memory_param',
          '按三级地址写入记忆参数，返回 MemParamErr（OK=1，长度错=-4，只读/未定义=-3）。',
          {
              'module': {'type': ['integer', 'string']},
              'obj': {'type': ['integer', 'string']},
              'item': {'type': ['integer', 'string']},
              'data_hex': {'type': 'string', 'description': '要写入的十六进制数据'},
          }, ['module', 'obj', 'item', 'data_hex']),
    _tool('diagnostics',
          '执行诊断动作：OTA 注入 NAK/丢 ACK/进 BOOT、日志追加/坏 CRC/重置、HPPC 标定、'
          '均衡、SOX 流开关、主动推 0xEE、健康锁存清除/告警注入。',
          {
              'action': {'type': 'string', 'enum': list(DIAG_ACTIONS)},
              'rec_type': {'type': 'integer', 'default': 0,
                           'description': 'log_append 的记录类型'},
              'slot': {'type': 'integer',
                       'description': 'log_bad_crc 的槽号，默认最后一个'},
              'mask': {'type': ['integer', 'string'], 'default': 0,
                       'description': 'health_set_alarm 的告警位掩码'},
          }, ['action']),
    _tool('get_log',
          '读取最近收发日志（方向、原始十六进制、指令名、中文摘要）。',
          {
              'limit': {'type': 'integer', 'default': 50,
                        'description': '返回条数 1~2000'},
              'direction': {'type': 'string',
                            'enum': ['RX', 'TX', 'PUSH', 'SYS'],
                            'description': '只看某个方向'},
          }),
]

RESOURCES = [
    {'uri': 'baiku://profiles', 'name': '可用 Profile 清单',
     'mimeType': 'application/json'},
    {'uri': 'baiku://state', 'name': '当前虚拟设备状态',
     'mimeType': 'application/json'},
    {'uri': 'baiku://logs', 'name': '最近 50 条帧日志',
     'mimeType': 'application/json'},
]


def _parse_int(value: Any, name: str, low: Optional[int] = None,
               high: Optional[int] = None) -> int:
    if isinstance(value, bool):
        raise ValueError(f'{name} 必须是整数')
    if isinstance(value, int):
        result = value
    elif isinstance(value, str):
        text = value.strip()
        result = int(text, 16 if text.lower().startswith('0x') else 10)
    else:
        raise ValueError(f'{name} 必须是整数')
    if low is not None and result < low:
        raise ValueError(f'{name} 不能小于 {low}')
    if high is not None and result > high:
        raise ValueError(f'{name} 不能大于 {high}')
    return result


def _parse_hex(value: Any, name: str = 'hex') -> bytes:
    if not isinstance(value, str):
        raise ValueError(f'{name} 必须是十六进制字符串')
    text = value.replace('0x', '').replace('0X', '')
    text = ''.join(text.split())
    if len(text) % 2:
        raise ValueError(f'{name} 的十六进制字符数必须为偶数')
    try:
        return bytes.fromhex(text)
    except ValueError as exc:
        raise ValueError(f'{name} 不是合法十六进制：{exc}') from exc


def _write_message(stdout, message: Dict[str, Any]):
    payload = json.dumps(message, ensure_ascii=False,
                         separators=(',', ':')).encode('utf-8')
    stdout.write(payload + b'\n')
    stdout.flush()


class McpServer:
    def __init__(self, session: Optional[SimulatorSession] = None):
        self.session = session or SimulatorSession()
        self._handlers = {
            'list_profiles': self._tool_list_profiles,
            'start_simulator': self._tool_start_simulator,
            'stop_simulator': self._tool_stop_simulator,
            'set_profile': self._tool_set_profile,
            'get_status': self._tool_get_status,
            'send_command': self._tool_send_command,
            'send_raw': self._tool_send_raw,
            'poll_async': self._tool_poll_async,
            'run_demo': self._tool_run_demo,
            'list_demo_commands': self._tool_list_demo_commands,
            'get_device_state': self._tool_get_device_state,
            'set_device_params': self._tool_set_device_params,
            'set_switch': self._tool_set_switch,
            'apply_scenario': self._tool_apply_scenario,
            'inject_fault': self._tool_inject_fault,
            'clear_faults': self._tool_clear_faults,
            'list_memory_params': self._tool_list_memory_params,
            'read_memory_param': self._tool_read_memory_param,
            'write_memory_param': self._tool_write_memory_param,
            'diagnostics': self._tool_diagnostics,
            'get_log': self._tool_get_log,
        }

    # ==================================================================
    # JSON-RPC 分发
    # ==================================================================
    def handle_request(self, request: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        method = request.get('method')
        request_id = request.get('id')
        if not isinstance(method, str):
            return self._error(request_id, -32600, 'Invalid Request')
        if method.startswith('notifications/') or 'id' not in request:
            return None
        try:
            if method == 'initialize':
                result = self._initialize(request.get('params') or {})
            elif method == 'ping':
                result = {}
            elif method == 'tools/list':
                result = {'tools': TOOL_SPECS}
            elif method == 'tools/call':
                result = self._call_tool(request.get('params') or {})
            elif method == 'resources/list':
                result = {'resources': RESOURCES}
            elif method == 'resources/read':
                result = self._read_resource(request.get('params') or {})
            else:
                return self._error(request_id, -32601, f'Method not found: {method}')
        except Exception as exc:
            traceback.print_exc(file=sys.stderr)
            return self._error(request_id, -32603, f'{type(exc).__name__}: {exc}')
        return {'jsonrpc': '2.0', 'id': request_id, 'result': result}

    def _initialize(self, params: Dict[str, Any]) -> Dict[str, Any]:
        requested = params.get('protocolVersion')
        version = requested if isinstance(requested, str) and requested else DEFAULT_PROTOCOL
        return {
            'protocolVersion': version,
            'capabilities': {
                'tools': {'listChanged': False},
                'resources': {'subscribe': False, 'listChanged': False},
            },
            'serverInfo': {'name': SERVER_NAME, 'version': SERVER_VERSION},
            'instructions': INSTRUCTIONS,
        }

    @staticmethod
    def _error(request_id: Any, code: int, message: str) -> Dict[str, Any]:
        return {'jsonrpc': '2.0', 'id': request_id,
                'error': {'code': code, 'message': message}}

    def _call_tool(self, params: Dict[str, Any]) -> Dict[str, Any]:
        name = params.get('name')
        arguments = params.get('arguments') or {}
        if not isinstance(arguments, dict):
            return self._tool_error('arguments 必须是对象')
        handler = self._handlers.get(name)
        if handler is None:
            return self._tool_error(f'未知工具：{name}')
        try:
            data = handler(arguments)
        except (ValueError, KeyError, RuntimeError, OSError) as exc:
            return self._tool_error(str(exc))
        except Exception as exc:
            traceback.print_exc(file=sys.stderr)
            return self._tool_error(f'{type(exc).__name__}: {exc}')
        text = json.dumps(data, ensure_ascii=False, indent=2, default=str)
        return {'content': [{'type': 'text', 'text': text}], 'isError': False}

    @staticmethod
    def _tool_error(message: str) -> Dict[str, Any]:
        return {'content': [{'type': 'text', 'text': message}], 'isError': True}

    def _read_resource(self, params: Dict[str, Any]) -> Dict[str, Any]:
        uri = params.get('uri')
        if uri == 'baiku://profiles':
            data = self.session.list_profiles()
        elif uri == 'baiku://state':
            data = self.session.get_device_state('all')
        elif uri == 'baiku://logs':
            data = self.session.get_log(50)
        else:
            raise ValueError(f'未知资源：{uri}')
        text = json.dumps(data, ensure_ascii=False, indent=2, default=str)
        return {'contents': [{'uri': uri, 'mimeType': 'application/json', 'text': text}]}

    # ==================================================================
    # 工具实现
    # ==================================================================
    def _profile_from_args(self, args: Dict[str, Any]):
        return build_profile(
            args.get('device', 'host'),
            args.get('version', 'v2'),
            role=args.get('role', 'master'),
            link=args.get('link', 'external'),
            ota_ver=args.get('ota_ver', 'v1.1'),
            emulate_quirks=bool(args.get('quirks', False)),
            mppt_accept_0x30=bool(args.get('mppt_accept_0x30', False)),
            mppt_plot_enabled=not bool(args.get('no_mppt_plot', False)),
        )

    def _tool_list_profiles(self, _args: Dict[str, Any]) -> Dict[str, Any]:
        return self.session.list_profiles()

    def _tool_start_simulator(self, args: Dict[str, Any]) -> Dict[str, Any]:
        return self.session.start(
            self._profile_from_args(args),
            transport=args.get('transport', 'none'),
            tcp_bind=args.get('tcp_bind', '127.0.0.1:7000'),
            port=args.get('port', 'COM1'),
            baud=_parse_int(args.get('baud', 115200), 'baud', 1, 4000000),
            demo_loop=bool(args.get('demo_loop', True)),
        )

    def _tool_stop_simulator(self, _args: Dict[str, Any]) -> Dict[str, Any]:
        return self.session.stop()

    def _tool_set_profile(self, args: Dict[str, Any]) -> Dict[str, Any]:
        return self.session.set_profile(self._profile_from_args(args))

    def _tool_get_status(self, _args: Dict[str, Any]) -> Dict[str, Any]:
        return self.session.status()

    def _tool_send_command(self, args: Dict[str, Any]) -> Dict[str, Any]:
        cmd = _parse_int(args.get('cmd'), 'cmd', 0, 255)
        payload = _parse_hex(args.get('payload_hex', ''), 'payload_hex')
        sn = _parse_int(args.get('sn', 0), 'sn', 0, 255)
        addr_arg = args.get('addr')
        addr = (_parse_int(addr_arg, 'addr', 0, 255)
                if addr_arg is not None else None)
        return self.session.send_command(cmd, payload, sn=sn, addr=addr)

    def _tool_send_raw(self, args: Dict[str, Any]) -> Dict[str, Any]:
        data = _parse_hex(args.get('hex'), 'hex')
        if not data:
            raise ValueError('hex 不能为空')
        return self.session.send_raw(data)

    def _tool_poll_async(self, _args: Dict[str, Any]) -> Dict[str, Any]:
        return self.session.poll_async()

    def _tool_run_demo(self, _args: Dict[str, Any]) -> Dict[str, Any]:
        return self.session.run_demo()

    def _tool_list_demo_commands(self, _args: Dict[str, Any]) -> Dict[str, Any]:
        return self.session.list_demo_commands()

    def _tool_get_device_state(self, args: Dict[str, Any]) -> Dict[str, Any]:
        return self.session.get_device_state(args.get('section', 'all'))

    def _tool_set_device_params(self, args: Dict[str, Any]) -> Dict[str, Any]:
        params = args.get('params')
        if not isinstance(params, dict):
            raise ValueError('params 必须是对象')
        return self.session.set_device_params(params)

    def _tool_set_switch(self, args: Dict[str, Any]) -> Dict[str, Any]:
        obj = args.get('obj')
        if isinstance(obj, str) and obj not in SWITCH_OBJECTS:
            obj = _parse_int(obj, 'obj', 0, 255)
        action = args.get('action', 'toggle')
        if isinstance(action, str) and action.lower() in ('on', 'off', 'toggle'):
            action = action.lower()
        elif isinstance(action, str):
            action = _parse_int(action, 'action', 0, 255)
        return self.session.set_switch(obj, action)

    def _tool_apply_scenario(self, args: Dict[str, Any]) -> Dict[str, Any]:
        return self.session.apply_scenario(args.get('name'))

    def _tool_inject_fault(self, args: Dict[str, Any]) -> Dict[str, Any]:
        return self.session.inject_fault(
            args.get('fault'), bool(args.get('enable', True)))

    def _tool_clear_faults(self, _args: Dict[str, Any]) -> Dict[str, Any]:
        return self.session.inject_fault('clear_all', True)

    def _tool_list_memory_params(self, _args: Dict[str, Any]) -> Dict[str, Any]:
        return self.session.list_memory_params()

    def _tool_read_memory_param(self, args: Dict[str, Any]) -> Dict[str, Any]:
        return self.session.read_memory_param(
            _parse_int(args.get('module'), 'module', 0, 255),
            _parse_int(args.get('obj'), 'obj', 0, 255),
            _parse_int(args.get('item'), 'item', 0, 255),
        )

    def _tool_write_memory_param(self, args: Dict[str, Any]) -> Dict[str, Any]:
        return self.session.write_memory_param(
            _parse_int(args.get('module'), 'module', 0, 255),
            _parse_int(args.get('obj'), 'obj', 0, 255),
            _parse_int(args.get('item'), 'item', 0, 255),
            _parse_hex(args.get('data_hex'), 'data_hex'),
        )

    def _tool_diagnostics(self, args: Dict[str, Any]) -> Dict[str, Any]:
        slot_arg = args.get('slot')
        return self.session.diagnostics(
            args.get('action'),
            rec_type=_parse_int(args.get('rec_type', 0), 'rec_type', 0, 255),
            slot=_parse_int(slot_arg, 'slot', 0, 65535) if slot_arg is not None else None,
            mask=_parse_int(args.get('mask', 0), 'mask', 0, 0xFFFFFFFF),
        )

    def _tool_get_log(self, args: Dict[str, Any]) -> Dict[str, Any]:
        direction = args.get('direction')
        return self.session.get_log(
            _parse_int(args.get('limit', 50), 'limit', 1, 2000),
            direction.upper() if isinstance(direction, str) else None,
        )


def run_stdio(server: Optional[McpServer] = None) -> int:
    server = server or McpServer()
    stdin = sys.stdin.buffer
    stdout = sys.stdout.buffer
    print(f'[{SERVER_NAME}] MCP stdio server ready', file=sys.stderr, flush=True)
    while True:
        line = stdin.readline()
        if not line:
            break
        line = line.strip()
        if not line:
            continue
        try:
            request = json.loads(line.decode('utf-8'))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            _write_message(stdout, {
                'jsonrpc': '2.0', 'id': None,
                'error': {'code': -32700, 'message': f'Parse error: {exc}'},
            })
            continue
        if not isinstance(request, dict):
            _write_message(stdout, {
                'jsonrpc': '2.0', 'id': None,
                'error': {'code': -32600, 'message': 'Invalid Request'},
            })
            continue
        response = server.handle_request(request)
        if response is not None:
            _write_message(stdout, response)
    return 0


def main() -> int:
    return run_stdio()


if __name__ == '__main__':
    sys.exit(main())
