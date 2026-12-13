# -*- coding: utf-8 -*-
"""
session.py - AI / 脚本操控会话

把引擎、传输线程、设备状态与帧日志封装成线程安全的会话对象，供
MCP Server（app/mcp_server.py）或外部脚本直接调用；不依赖 Tk 与串口。
transport='none' 时完全离线：调用方喂帧，引擎同步返回应答。
"""

from __future__ import annotations

import threading
import time
from collections import deque
from dataclasses import fields, is_dataclass
from typing import Any, Deque, Dict, List, Optional

from ..protocol.codec import BaikuFrame, BaikuStreamDecoder
from ..protocol.common import MemParamErr, SwitchObject
from ..transport import (
    DemoTransport, SerialTransport, TcpTransport, build_demo_commands,
    console_addr, parse_endpoint,
)
from .device import VirtualDeviceState
from .engine import BaikuSimulatorEngine, CMD_NAME_MAP, DEV_STATE_CN
from .profile import (
    DEVICE_HOST, DeviceProfile, LINK_EXTERNAL, ROLE_MASTER, VERSION_CHOICES,
    build_profile, preset_profiles,
)

TRANSPORT_NONE = 'none'
TRANSPORT_CHOICES = ('none', 'tcp', 'serial', 'demo', 'virtual')

FAULT_TYPES = (
    'sys_ot', 'sys_ut', 'bus_ov', 'bus_uv', 'sys_ol',
    'bms_fault', 'afe_fault', 'cell_ov', 'cell_uv',
    'dcac_fault', 'mppt_fault', 'usb_fault', 'dc_fault', 'clear_all',
)

SCENARIOS = ('discharge_1500w', 'micro_balance', 'fast_charge', 'standby_zero')

SWITCH_OBJECTS = {
    'system': SwitchObject.SYSTEM, 'usb': SwitchObject.USB,
    'light': SwitchObject.LIGHT, 'dcac': SwitchObject.DCAC,
    'dc': SwitchObject.DC, 'dcac_chg': SwitchObject.DCAC_CHG,
    'mppt': SwitchObject.MPPT_CHG, 'buzzer': SwitchObject.BUZZER,
    'limit_curr': SwitchObject.LIMIT_CURR, 'thermal': SwitchObject.THERMAL,
    'chg_mos': SwitchObject.CHG_MOS, 'dsg_mos': SwitchObject.DSG_MOS,
}

MEM_ERR_NAMES = {
    MemParamErr.OK: 'OK',
    MemParamErr.NULL_PTR: 'NULL_PTR',
    MemParamErr.MODULE_UNSUPPORTED: 'MODULE_UNSUPPORTED',
    MemParamErr.NOT_DEFINED: 'NOT_DEFINED',
    MemParamErr.LEN_MISMATCH: 'LEN_MISMATCH',
    MemParamErr.PERSIST_FAIL: 'PERSIST_FAIL',
    MemParamErr.VALIDATE_FAIL: 'VALIDATE_FAIL',
    MemParamErr.BAD_PAYLOAD_LEN: 'BAD_PAYLOAD_LEN',
}

DIAG_ACTIONS = (
    'ota_inject_nak', 'ota_drop_ack', 'ota_enter_boot',
    'log_append', 'log_bad_crc', 'log_reset',
    'calib_enter', 'calib_abort', 'balance_status', 'balance_off',
    'sox_default', 'sox_off', 'push_plot',
    'health_clear_latch', 'health_set_alarm',
)

# 允许 set_device_params 修改的字段：dataclass 全部字段去掉复杂/内部项
_SETTABLE_FIELDS = {
    f.name for f in fields(VirtualDeviceState)
} - {'para_slots', '_active_bms_faults', 'last_tick_time', '_cell_ripple', '_pv_volt_ripple'}


def _jsonable(value: Any) -> Any:
    if is_dataclass(value) and not isinstance(value, type):
        return {f.name: _jsonable(getattr(value, f.name)) for f in fields(value)}
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (set, frozenset)):
        return sorted((_jsonable(v) for v in value), key=str)
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    if isinstance(value, bytes):
        return value.hex(' ').upper()
    return value


class SimulatorSession:
    def __init__(self, profile: Optional[DeviceProfile] = None,
                 device: Optional[VirtualDeviceState] = None):
        profile = profile or DeviceProfile()
        self._validate_profile(profile)
        self.device = device or VirtualDeviceState()
        self.engine = BaikuSimulatorEngine(profile, self.device)
        self._lock = threading.RLock()
        self._log_lock = threading.Lock()
        self._log: Deque[Dict[str, Any]] = deque(maxlen=2000)
        self._log_seq = 0
        self._transport = None
        self._transport_kind = TRANSPORT_NONE
        self._transport_info = ''
        self._pump_thread: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self._demo_loop = True
        self.engine.log_callback = self._record

    # ==================================================================
    # 传输
    # ==================================================================
    def start(self, profile: DeviceProfile, transport: str = TRANSPORT_NONE,
              tcp_bind: str = '127.0.0.1:7000', port: str = 'COM1',
              baud: int = 115200, demo_loop: bool = True) -> Dict[str, Any]:
        if transport not in TRANSPORT_CHOICES:
            raise ValueError(f'未知传输方式 {transport}，可选 {TRANSPORT_CHOICES}')
        self.stop()
        self._validate_profile(profile)
        with self._lock:
            self.engine.set_profile(profile)
            if not self.engine.supported:
                raise ValueError(f'{profile.describe()} 尚未实现，请调用 list_profiles 查看可用组合')

        if transport == TRANSPORT_NONE:
            return self.status()

        if transport == 'tcp':
            host, tcp_port = parse_endpoint(tcp_bind)
            link = TcpTransport(host, tcp_port, on_event=self._on_transport_event)
            info = f'TCP 监听 {host}:{link.port}'
        elif transport == 'serial':
            link = SerialTransport(port, baud)
            info = f'串口 {port} @ {baud} 8N1'
        elif transport == 'demo':
            link = DemoTransport(profile, loop=demo_loop, on_event=self._on_transport_event)
            info = f'演示脚本 {len(link.frames)} 帧'
        else:
            link, info = self._build_virtual_transport(baud)

        with self._lock:
            self._transport = link
            self._transport_kind = transport
            self._transport_info = info
            self._demo_loop = demo_loop
            self._stop.clear()
        self._pump_thread = threading.Thread(
            target=self._pump_loop, name='baiku-session-pump', daemon=True)
        self._pump_thread.start()
        return self.status()

    def _build_virtual_transport(self, baud: int):
        from ..usbip_serial import UsbipSerialTransport, is_usbip_driver_ready
        from ..virtual_serial import driver_running, ensure_pair

        if is_usbip_driver_ready():
            link = UsbipSerialTransport(on_event=self._on_transport_event)
            return link, f'虚拟 USB 串口 {link.com_port}'
        if driver_running():
            pair = ensure_pair()
            link = SerialTransport(pair.sim_port, baud)
            return link, f'虚拟串口 {pair.sim_port}（上位机请打开 {pair.host_port}）'
        raise RuntimeError('未检测到已运行的虚拟串口驱动，请先执行 python main.py --install-usbip')

    def stop(self) -> Dict[str, Any]:
        self._stop.set()
        with self._lock:
            link = self._transport
            self._transport = None
            self._transport_kind = TRANSPORT_NONE
            self._transport_info = ''
        if link is not None:
            link.close()
        thread = self._pump_thread
        self._pump_thread = None
        if thread is not None and thread.is_alive():
            thread.join(timeout=1.0)
        return {'stopped': True, 'transport': TRANSPORT_NONE}

    def _pump_loop(self):
        while not self._stop.is_set():
            with self._lock:
                link = self._transport
            if link is None:
                break
            try:
                data = link.read(256)
                packets: List[bytes] = []
                with self._lock:
                    if self._transport is not link:
                        break
                    if data:
                        packets.extend(self.engine.process_incoming_bytes(data))
                    packets.extend(self.engine.poll_async_packets())
                    self.engine.device.tick()
                for pkt in packets:
                    link.write(pkt)
            except Exception as exc:
                if not self._stop.is_set():
                    self._on_transport_event(f'传输线程异常：{exc}')
                break
            time.sleep(0.005)

    def _on_transport_event(self, msg: str):
        self._record('SYS', '', '传输事件', msg)

    def set_profile(self, profile: DeviceProfile) -> Dict[str, Any]:
        self._validate_profile(profile)
        with self._lock:
            self.engine.set_profile(profile)
            if not self.engine.supported:
                raise ValueError(f'{profile.describe()} 尚未实现，请调用 list_profiles 查看可用组合')
            demo = self._transport_kind == 'demo'
        if demo:
            return self.start(profile, transport='demo', demo_loop=self._demo_loop)
        return self.status()

    @staticmethod
    def _validate_profile(profile: DeviceProfile):
        versions = VERSION_CHOICES.get(profile.device)
        if not versions:
            raise ValueError(f'未知设备 {profile.device}，可选 {sorted(VERSION_CHOICES)}')
        if profile.version not in versions:
            raise ValueError(
                f'{profile.device} 不支持版本 {profile.version}，可选 {versions}')

    # ==================================================================
    # 收发
    # ==================================================================
    def send_command(self, cmd: int, payload: bytes = b'', sn: int = 0,
                     addr: Optional[int] = None) -> Dict[str, Any]:
        with self._lock:
            tx_addr = console_addr(self.engine.profile) if addr is None else addr
            frame = BaikuFrame(tx_addr, cmd, sn, payload)
            start = self._current_seq()
            self.engine.process_incoming_bytes(frame.encode())
            entries = self._logs_since(start)
        return {
            'tx': self._frame_info(frame),
            'replies': [self._decode_entry(e) for e in entries if e['direction'] != 'RX'],
            'log': entries,
        }

    def send_raw(self, data: bytes) -> Dict[str, Any]:
        with self._lock:
            start = self._current_seq()
            self.engine.process_incoming_bytes(data)
            entries = self._logs_since(start)
        return {
            'tx': {'raw_hex': data.hex(' ').upper()},
            'replies': [self._decode_entry(e) for e in entries if e['direction'] != 'RX'],
            'log': entries,
        }

    def poll_async(self) -> Dict[str, Any]:
        with self._lock:
            start = self._current_seq()
            self.engine.poll_async_packets()
            entries = self._logs_since(start)
        frames = [self._decode_entry(e) for e in entries if e['direction'] != 'RX']
        return {'count': len(frames), 'frames': frames, 'log': entries}

    def run_demo(self) -> Dict[str, Any]:
        results = []
        for label, cmd, payload in build_demo_commands(self.engine.profile):
            result = self.send_command(cmd, payload)
            results.append({
                'label': label, 'cmd': cmd, 'tx': result['tx'],
                'replies': result['replies'],
            })
        return {
            'profile': self.engine.profile.describe(),
            'count': len(results),
            'results': results,
        }

    def list_demo_commands(self) -> Dict[str, Any]:
        commands = [
            {'label': label, 'cmd': cmd, 'payload_hex': payload.hex(' ').upper()}
            for label, cmd, payload in build_demo_commands(self.engine.profile)
        ]
        return {'profile': self.engine.profile.describe(), 'count': len(commands),
                'commands': commands}

    # ==================================================================
    # 状态与参数
    # ==================================================================
    def status(self) -> Dict[str, Any]:
        with self._lock:
            link = self._transport
            return {
                'profile': self.engine.profile.describe(),
                'device': self.engine.profile.device,
                'version': self.engine.profile.version,
                'role': self.engine.profile.role,
                'link': self.engine.profile.link,
                'supported': self.engine.supported,
                'transport': {
                    'kind': self._transport_kind,
                    'info': self._transport_info,
                    'running': link is not None,
                    'connected': bool(getattr(link, 'connected', False)),
                },
                'engine': self.engine.snapshot(),
                'log_count': len(self._log),
            }

    def list_profiles(self) -> Dict[str, Any]:
        profiles = []
        for desc, p in preset_profiles():
            profiles.append({
                'describe': desc, 'device': p.device, 'version': p.version,
                'role': p.role, 'link': p.link,
                'rx_addrs': [f'0x{a:02X}' for a in sorted(p.rx_addrs)],
                'tx_addr': f'0x{p.tx_addr:02X}',
            })
        return {'count': len(profiles), 'profiles': profiles}

    def get_device_state(self, section: str = 'all') -> Dict[str, Any]:
        with self._lock:
            d = self.engine.device
            builders = {
                'overview': self._state_overview,
                'states': self._state_states,
                'battery': self._state_battery,
                'cells': self._state_cells,
                'power': self._state_power,
                'faults': self._state_faults,
                'para': self._state_para,
                'versions': self._state_versions,
                'rtc': self._state_rtc,
            }
            if section == 'raw':
                return _jsonable(d)
            if section == 'all':
                data = {name: builder(d) for name, builder in builders.items()}
                data['profile'] = self.engine.profile.describe()
                data['engine'] = self.engine.snapshot()
                return data
            if section not in builders:
                raise ValueError(f'未知 section {section}，可选 all/raw/{" / ".join(builders)}')
            return builders[section](d)

    def set_device_params(self, params: Dict[str, Any]) -> Dict[str, Any]:
        if not isinstance(params, dict):
            raise ValueError('params 必须是对象')
        applied: Dict[str, Any] = {}
        errors: List[str] = []
        with self._lock:
            d = self.engine.device
            for name, value in params.items():
                if name not in _SETTABLE_FIELDS:
                    errors.append(f'{name}: 不允许修改')
                    continue
                if name == 'para_online_num':
                    if not self._is_int(value) or not 1 <= value <= 16:
                        errors.append(f'{name}: 需要 1~16 的整数')
                        continue
                    d.set_para_online(value)
                    applied[name] = d.para_online_num
                    continue
                if name == 'cell_volts_mv':
                    if not self._valid_int_list(value, 16, 0, 6000):
                        errors.append(f'{name}: 需要 16 个 0~6000 的整数')
                        continue
                    d.cell_volts_mv = list(value)
                    d.recompute_total_from_cells()
                    applied[name] = list(d.cell_volts_mv)
                    applied['bat_volt'] = d.bat_volt
                    continue
                if name in ('soc', 'soh') and (not self._is_int(value) or not 0 <= value <= 100):
                    errors.append(f'{name}: 需要 0~100 的整数')
                    continue
                if name in ('chg_perm', 'dsg_perm', 'limit_curr_on') and value not in (0, 1):
                    errors.append(f'{name}: 需要 0 或 1')
                    continue
                if not self._type_matches(getattr(d, name), value):
                    errors.append(f'{name}: 类型不匹配（当前为 {type(getattr(d, name)).__name__}）')
                    continue
                setattr(d, name, value)
                applied[name] = value
        return {'applied': applied, 'errors': errors}

    def set_switch(self, obj: Any, action: Any) -> Dict[str, Any]:
        if isinstance(obj, str):
            key = obj.lower()
            if key not in SWITCH_OBJECTS:
                raise ValueError(f'未知开关对象 {obj}，可选 {sorted(SWITCH_OBJECTS)}')
            obj_id = SWITCH_OBJECTS[key]
        else:
            obj_id = int(obj)
            key = next((k for k, v in SWITCH_OBJECTS.items() if v == obj_id), str(obj_id))
        if action in ('on', 'ON', True):
            act = 1
        elif action in ('off', 'OFF', False):
            act = 0
        elif action in ('toggle', 'TOGGLE', 0xFF, '0xFF'):
            act = 0xFF
        else:
            act = int(action)
        if act not in (0, 1, 0xFF):
            raise ValueError('action 只支持 on/off/toggle 或 0/1/255')
        with self._lock:
            state = self.engine.device.handle_switch_command(obj_id, act)
        if state == -1:
            raise ValueError(f'对象 0x{obj_id:02X} 不支持开关控制')
        return {'object': key, 'object_id': obj_id, 'action': act, 'state': state}

    def apply_scenario(self, name: str) -> Dict[str, Any]:
        if name not in SCENARIOS:
            raise ValueError(f'未知工况 {name}，可选 {SCENARIOS}')
        with self._lock:
            self.engine.device.apply_preset_scenario(name)
            return {'scenario': name,
                    'overview': self._state_overview(self.engine.device),
                    'power': self._state_power(self.engine.device)}

    def inject_fault(self, fault: str, enable: bool = True) -> Dict[str, Any]:
        if fault not in FAULT_TYPES:
            raise ValueError(f'未知故障 {fault}，可选 {FAULT_TYPES}')
        with self._lock:
            self.engine.inject_fault(fault, enable)
            d = self.engine.device
            return {'fault': fault, 'enabled': enable,
                    'faults': self._state_faults(d), 'states': self._state_states(d)}

    # ==================================================================
    # 记忆参数
    # ==================================================================
    def _mem_store(self, module: int):
        if module == 0x02 and self.engine.profile.device == DEVICE_HOST:
            return self.engine.bms_mem
        return self.engine.mem

    def list_memory_params(self) -> Dict[str, Any]:
        with self._lock:
            stores = [('local', self.engine.mem)]
            if self.engine.profile.device == DEVICE_HOST:
                stores.append(('bms', self.engine.bms_mem))
            items = []
            seen = set()
            for store_name, store in stores:
                for (module, obj, item), meta in sorted(store.items.items()):
                    key = (module, obj, item)
                    if key in seen:
                        continue
                    seen.add(key)
                    items.append({
                        'store': store_name, 'module': module, 'obj': obj,
                        'item': item, 'length': meta.length,
                        'writable': meta.writable,
                    })
        return {'profile': self.engine.profile.describe(),
                'count': len(items), 'items': items}

    def read_memory_param(self, module: int, obj: int, item: int) -> Dict[str, Any]:
        with self._lock:
            store = self._mem_store(module)
            data = store.read(module, obj, item)
        if data is None:
            raise ValueError(f'记忆参数 ({module:02X},{obj:02X},{item:02X}) 不存在')
        return {'module': module, 'obj': obj, 'item': item,
                'length': len(data), 'data_hex': data.hex(' ').upper()}

    def write_memory_param(self, module: int, obj: int, item: int,
                           data: bytes) -> Dict[str, Any]:
        with self._lock:
            store = self._mem_store(module)
            result = store.write(module, obj, item, data)
        return {'module': module, 'obj': obj, 'item': item,
                'length': len(data), 'result': result,
                'result_name': MEM_ERR_NAMES.get(result, str(result))}

    # ==================================================================
    # 诊断动作
    # ==================================================================
    def diagnostics(self, action: str, rec_type: int = 0,
                    slot: Optional[int] = None, mask: int = 0) -> Dict[str, Any]:
        if action not in DIAG_ACTIONS:
            raise ValueError(f'未知诊断动作 {action}，可选 {DIAG_ACTIONS}')
        with self._lock:
            if action == 'ota_inject_nak':
                ota = self.engine.ota
                ota.inject_nak_at_packet = max(1, ota.received_packs + 1)
                detail = {'inject_nak_at_packet': ota.inject_nak_at_packet}
                frames = []
            elif action == 'ota_drop_ack':
                self.engine.ota.drop_ack_once = True
                detail = {'drop_ack_once': True}
                frames = []
            elif action == 'ota_enter_boot':
                self.engine.ota.enter_boot()
                detail = {'progress': self.engine.ota.progress()}
                frames = []
            elif action == 'log_append':
                seq = self.engine.log.append_record(rec_type)
                detail = {'record_seq': seq, 'used_slots': self.engine.log.used_slots()}
                frames = []
            elif action == 'log_bad_crc':
                used = self.engine.log.used_slots()
                target = self.engine.log.latest_slot() if slot is None else slot
                if target is not None:
                    self.engine.log.inject_bad_crc(target)
                detail = {'slot': target, 'used_slots': used}
                frames = []
            elif action == 'log_reset':
                self.engine.log.reset(b'\x5A', time.monotonic(), external_bms=False)
                frames = self._flush_async()
                detail = {'reset_in_progress': self.engine.log.reset_in_progress}
            elif action == 'calib_enter':
                frames = self.engine.calib.handle(
                    bytes([0x00, 0x01]) + (0x48505043).to_bytes(4, 'little'),
                    time.monotonic())
                detail = {'calib_state': getattr(self.engine.calib, 'state', None)}
            elif action == 'calib_abort':
                frames = self.engine.calib.handle(bytes([0x02]), time.monotonic())
                detail = {'calib_state': getattr(self.engine.calib, 'state', None)}
            elif action == 'balance_status':
                frames = self.engine.balance.handle(bytes([0x00]), time.monotonic())
                detail = {
                    'ctrl_mode': self.engine.balance.ctrl_mode,
                    'hw_mask': self.device.bal_state,
                    'manual_mask': self.engine.balance.manual_mask,
                }
            elif action == 'balance_off':
                payload = bytes([0x01, 0x03]) + (0x42414C44).to_bytes(4, 'little') + bytes(4)
                frames = self.engine.balance.handle(payload, time.monotonic())
                detail = {}
            elif action == 'sox_default':
                frames = self.engine.sox.handle(bytes([0x00, 0xFA, 0x00, 0x04]))
                detail = {'mask': '0x00FA'}
            elif action == 'sox_off':
                frames = self.engine.sox.handle(bytes([0x00, 0x00, 0x00, 0x04]))
                detail = {'mask': '0x0000'}
            elif action == 'push_plot':
                frames = self._flush_async(extra=1.0, send=True)
                detail = {'async_frames': len(frames)}
            elif action == 'health_clear_latch':
                self.engine.health.latch_mask = 0
                self.engine.health.active_mask = 0
                detail = {'latch_mask': 0, 'active_mask': 0}
                frames = []
            else:  # health_set_alarm
                self.engine.set_health_alarm(mask)
                detail = {'latch_mask': self.engine.health.latch_mask,
                          'active_mask': self.engine.health.active_mask}
                frames = []
            return {'action': action, 'detail': detail,
                    'frames': self._encode_frames(frames)}

    def _flush_async(self, extra: float = 0.0, send: bool = False) -> List[Dict[str, Any]]:
        start = self._current_seq()
        packets = self.engine.poll_async_packets(time.monotonic() + extra)
        entries = [e for e in self._logs_since(start) if e['direction'] != 'RX']
        if send and self._transport is not None:
            for pkt in packets:
                self._transport.write(pkt)
        return [self._decode_entry(e) for e in entries]

    def _encode_frames(self, frames: Any) -> List[Dict[str, Any]]:
        if not frames:
            return []
        if isinstance(frames[0], dict):
            return frames
        out = []
        for cmd, payload, sn in frames:
            frame = BaikuFrame(self.engine.profile.tx_addr, cmd, sn, payload)
            out.append({
                'cmd': cmd, 'sn': sn,
                'payload_hex': payload.hex(' ').upper(),
                'raw_hex': frame.encode().hex(' ').upper(),
            })
        return out

    # ==================================================================
    # 日志
    # ==================================================================
    def get_log(self, limit: int = 50, direction: Optional[str] = None) -> Dict[str, Any]:
        with self._log_lock:
            entries = list(self._log)
        if direction:
            wanted = direction.upper()
            entries = [e for e in entries if e['direction'] == wanted]
        entries = entries[-max(1, int(limit)):]
        return {'count': len(entries), 'entries': [dict(e) for e in entries]}

    def _record(self, direction: str, raw_hex: str, name: str, summary: str):
        with self._log_lock:
            self._log_seq += 1
            self._log.append({
                'seq': self._log_seq,
                'time': time.strftime('%H:%M:%S'),
                'direction': direction,
                'raw_hex': raw_hex,
                'name': name,
                'summary': summary,
            })

    def _current_seq(self) -> int:
        with self._log_lock:
            return self._log_seq

    def _logs_since(self, seq: int) -> List[Dict[str, Any]]:
        with self._log_lock:
            return [dict(e) for e in self._log if e['seq'] > seq]

    # ==================================================================
    # 辅助
    # ==================================================================
    def _frame_info(self, frame: BaikuFrame) -> Dict[str, Any]:
        return {
            'addr': frame.addr, 'cmd': frame.cmd, 'sn': frame.sn,
            'cmd_name': CMD_NAME_MAP.get(frame.cmd, ''),
            'payload_hex': frame.payload.hex(' ').upper(),
            'raw_hex': frame.encode().hex(' ').upper(),
        }

    def _decode_entry(self, entry: Dict[str, Any]) -> Dict[str, Any]:
        raw_hex = entry.get('raw_hex') or ''
        data = bytes.fromhex(raw_hex) if raw_hex else b''
        base = {'direction': entry['direction'], 'name': entry['name'],
                'summary': entry['summary'], 'raw_hex': raw_hex}
        if data.startswith(b'\xAA'):
            frames = BaikuStreamDecoder(accepted_addrs=None).feed(data)
            if len(frames) == 1:
                f = frames[0]
                base.update({
                    'kind': 'frame', 'addr': f.addr, 'cmd': f.cmd,
                    'cmd_name': CMD_NAME_MAP.get(f.cmd, ''),
                    'sn': f.sn, 'payload_hex': f.payload.hex(' ').upper(),
                })
                return base
        base.update({'kind': 'raw', 'text': data.decode('utf-8', 'replace')})
        return base

    @staticmethod
    def _is_int(value: Any) -> bool:
        return isinstance(value, int) and not isinstance(value, bool)

    @staticmethod
    def _valid_int_list(value: Any, length: int, low: int, high: int) -> bool:
        return (isinstance(value, list) and len(value) == length
                and all(isinstance(v, int) and not isinstance(v, bool)
                        and low <= v <= high for v in value))

    @staticmethod
    def _type_matches(current: Any, value: Any) -> bool:
        if isinstance(current, bool):
            return isinstance(value, bool)
        if isinstance(current, int):
            return isinstance(value, int) and not isinstance(value, bool)
        if isinstance(current, float):
            return isinstance(value, (int, float)) and not isinstance(value, bool)
        if isinstance(current, str):
            return isinstance(value, str)
        if isinstance(current, list):
            return (isinstance(value, list) and len(value) == len(current)
                    and all(isinstance(v, int) and not isinstance(v, bool) for v in value))
        return False

    # ------------------------------------------------------------------
    # 状态分片
    # ------------------------------------------------------------------
    @staticmethod
    def _state_overview(d: VirtualDeviceState) -> Dict[str, Any]:
        pin, pout, net = d.get_net_power()
        return {
            'sys_state': d.sys_state,
            'sys_state_cn': DEV_STATE_CN.get(d.sys_state, str(d.sys_state)),
            'work_state': d.work_state,
            'flow_direction': d.get_flow_direction(),
            'bat_volt_v': round(d.bat_volt / 100, 2),
            'bat_curr_a': round(d.bat_curr / 100, 2),
            'bat_power_w': d.bat_power_w,
            'soc': d.soc, 'soh': d.soh,
            'in_power_w': pin, 'out_power_w': pout, 'net_power_w': net,
            'active_alarms': d.get_active_alarm_count(),
            'auto_tick_enabled': d.auto_tick_enabled,
            'uptime_ms': d.uptime_ms,
        }

    @staticmethod
    def _state_states(d: VirtualDeviceState) -> Dict[str, Any]:
        keys = (
            'sys_state', 'usb_state', 'led_state', 'dcac_state', 'dc_state',
            'mppt_state', 'bms_state', 'host_state', 'megmeet_ac_state',
            'megmeet_dc_state', 'dcac_chg_state', 'dcac_dischg_state',
            'chg_mos_state', 'dsg_mos_state', 'prechg_mos_state', 'thermal_state',
        )
        data = {k: getattr(d, k) for k in keys}
        data['limit_curr_on'] = d.limit_curr_on
        return data

    @staticmethod
    def _state_battery(d: VirtualDeviceState) -> Dict[str, Any]:
        keys = (
            'bat_volt', 'bat_curr', 'soc', 'soh', 'chg_perm', 'dsg_perm',
            'log_lock', 'bat_temp_max', 'bat_temp_min', 'chg_full_min',
            'dsg_empty_min', 'cycle_cnt', 'full_cap_ah', 'chg_cap_as',
            'dsg_cap_as', 'full_cap_as', 'algo_soc_avg', 'algo_soc_min',
            'algo_soc_max', 'algo_soh', 'ocv_cal_active', 'algo_degraded',
            'bat_state', 'work_state',
        )
        return {k: getattr(d, k) for k in keys}

    @staticmethod
    def _state_cells(d: VirtualDeviceState) -> Dict[str, Any]:
        return {
            'count': len(d.cell_volts_mv),
            'volts_mv': list(d.cell_volts_mv),
            'max_mv': d.cell_max_mv, 'min_mv': d.cell_min_mv,
            'max_idx': d.cell_max_idx, 'min_idx': d.cell_min_idx,
            'soc': list(d.cell_soc),
            'delta_q': list(d.cell_delta_q),
            'temps_c': list(d.cell_temps_c),
            'mos_temp_c': d.mos_temp_c, 'board_temp_c': d.board_temp_c,
            'afe_state': d.afe_state, 'bal_state': d.bal_state,
            'cadc_curr': d.cadc_curr,
        }

    @staticmethod
    def _state_power(d: VirtualDeviceState) -> Dict[str, Any]:
        pin, pout, net = d.get_net_power()
        keys = (
            'pv_volt', 'pv_curr', 'pv_pwr', 'pv_temp', 'mppt_work_mode',
            'mppt_chg_pwr_set', 'dcac_chg_pwr_set', 'mppt_in_pwr_rating',
            'dcac_in_pwr_rating', 'chg_channel', 'pcb_temp',
            'ac_in_volt', 'ac_in_curr', 'ac_in_pwr', 'ac_in_freq',
            'ac_out_volt', 'ac_out_curr', 'ac_out_pwr', 'ac_out_freq',
            'usb_in_volt', 'usb_in_curr', 'usb_total_pwr', 'usb_wireless_pwr',
            'usb_typec_pwr', 'usb_temp',
            'dc_in_volt', 'dc_in_curr', 'dc_out_volt', 'dc_out_curr',
            'dc_total_pwr', 'dc_temp',
        )
        data = {k: getattr(d, k) for k in keys}
        data.update({'in_power_w': pin, 'out_power_w': pout, 'net_power_w': net})
        return data

    @staticmethod
    def _state_faults(d: VirtualDeviceState) -> Dict[str, Any]:
        keys = (
            'sys_err_code', 'bms_ext_err_u32', 'bms_host_err_u32',
            'bms_host_err_u64', 'afe_err_u16', 'dcac_err_u32',
            'mppt_err_u32', 'mppt_rx_err_u16', 'usb_err_u16', 'dc_err_u8',
        )
        data = {k: getattr(d, k) for k in keys}
        data['dcac_rx_errs'] = list(d.dcac_rx_errs)
        data['active_bms_faults'] = sorted(d._active_bms_faults)
        data['active_alarm_count'] = d.get_active_alarm_count()
        return data

    @staticmethod
    def _state_para(d: VirtualDeviceState) -> Dict[str, Any]:
        slots = []
        for slot in d.para_slots:
            if not slot.online:
                continue
            slots.append({
                'dev_id': slot.dev_id, 'soc': slot.soc, 'state': slot.state,
                'volt': slot.volt, 'curr': slot.curr, 'cap': slot.cap,
                'max_chg_pwr': slot.max_chg_pwr, 'max_dsg_pwr': slot.max_dsg_pwr,
                'err': slot.err, 'temp_max': slot.temp_max, 'temp_min': slot.temp_min,
                'cell_max_mv': slot.cell_max_mv, 'cell_min_mv': slot.cell_min_mv,
            })
        return {
            'online_num': d.para_online_num, 'dev_state': d.para_dev_state,
            'work_state': d.para_work_state, 'mode': d.para_mode,
            'self_id': d.para_self_id, 'slots': slots,
        }

    @staticmethod
    def _state_versions(d: VirtualDeviceState) -> Dict[str, Any]:
        keys = (
            'main_sw_ver', 'main_hw_ver', 'bms_sw_ver', 'bms_hw_ver',
            'dcac_sw_ver', 'dcac_sw_ver2', 'dcac_ac_ver', 'dcac_ac_ver2',
            'mppt_sw_ver', 'mppt_in_type', 'build_date', 'build_time',
            'uid_words', 'print_mask_app', 'print_mask_boot',
        )
        return {k: getattr(d, k) for k in keys}

    @staticmethod
    def _state_rtc(d: VirtualDeviceState) -> Dict[str, Any]:
        keys = ('rtc_year', 'rtc_week', 'rtc_month', 'rtc_day',
                'rtc_hour', 'rtc_minute', 'rtc_second')
        return {k: getattr(d, k) for k in keys}
