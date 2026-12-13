# -*- coding: utf-8 -*-
"""
engine.py - 仿真调度引擎

职责：帧收发、Profile 路由、异步主动推送队列、日志回调与统计。
被动应答走 process_incoming_bytes()，主动帧（日志流 / OTA 重催 / 健康快照）
由 poll_async_packets() 输出，串口线程与测试套件共用同一入口。
"""

from __future__ import annotations

import struct
import threading
import time
from typing import Callable, Dict, List, Optional

from ..protocol.codec import BaikuFrame, BaikuStreamDecoder, RawBytesPacket
from ..protocol.common import DevState, InOutState
from .device import VirtualDeviceState
from .health_manager import HealthManager
from .log_manager import LogManager
from .mem_store import MemStore
from .ota_manager import OtaManager
from .profile import DEVICE_BMS, DEVICE_HOST, DEVICE_MPPT, DeviceProfile, build_profile
from .bms_advanced import BalanceManager, CalibManager
from .sox_manager import SoxManager
from .handlers.bms_handler import BmsHandler
from .handlers.host_handler import HostHandler
from .handlers.mppt_handler import MpptHandler

CMD_NAME_MAP = {
    0x00: '0x00 心跳', 0x01: '0x01 开关控制', 0x02: '0x02 开关应答',
    0x03: '0x03 获取模块状态', 0x04: '0x04 模块状态应答',
    0x05: '0x05 更新时间', 0x06: '0x06 更新时间应答',
    0x07: '0x07 获取运行概览', 0x08: '0x08 运行概览应答',
    0x09: '0x09 获取BMS参数', 0x0A: '0x0A BMS参数应答',
    0x0B: '0x0B 获取DCAC参数', 0x0C: '0x0C DCAC参数应答',
    0x0D: '0x0D 获取MPPT参数', 0x0E: '0x0E MPPT参数应答',
    0x0F: '0x0F 获取USB参数', 0x10: '0x10 USB参数应答',
    0x11: '0x11 获取DC参数', 0x12: '0x12 DC参数应答',
    0x13: '0x13 获取System参数', 0x14: '0x14 System参数应答',
    0x17: '0x17 获取并机任务', 0x18: '0x18 并机任务应答',
    0x19: '0x19 获取并机接收记录', 0x1A: '0x1A 并机接收记录应答',
    0x1B: '0x1B 获取AFE任务', 0x1C: '0x1C AFE任务应答',
    0x1D: '0x1D 获取AFE采集参数', 0x1E: '0x1E AFE采集参数应答',
    0x40: '0x40 设置充电功率', 0x41: '0x41 充电功率应答',
    0x44: '0x44 系统校准', 0x45: '0x45 校准应答',
    0x80: '0x80 读取记忆参数', 0x81: '0x81 读取记忆参数应答',
    0x82: '0x82 写入记忆参数', 0x83: '0x83 写入记忆参数应答',
    0x84: '0x84 设置Print掩码', 0x85: '0x85 设置Print掩码应答',
    0x86: '0x86 读取Print掩码', 0x87: '0x87 读取Print掩码应答',
    0x88: '0x88 系统设置/升级入口', 0x89: '0x89 系统设置应答',
    0x8A: '0x8A 解锁运行日志', 0x8B: '0x8B 解锁运行日志应答',
    0x8C: '0x8C 读取电池保护参数', 0x8D: '0x8D 电池保护参数应答',
    0xB0: '0xB0 获取测试参数', 0xB1: '0xB1 测试参数应答',
    0xB2: '0xB2 错误日志文本流', 0xB4: '0xB4 批量读取运行日志',
    0xB5: '0xB5 运行日志记录', 0xB6: '0xB6 读取指定槽日志',
    0xB7: '0xB7 指定槽日志应答', 0xB8: '0xB8 重置运行日志',
    0xB9: '0xB9 重置运行日志应答',
    0xC0: '0xC0 Host升级通知', 0xC1: '0xC1 升级通知应答',
    0xC2: '0xC2 设置升级协议', 0xC3: '0xC3 升级协议应答',
    0xC4: '0xC4 请求开始/重发', 0xC5: '0xC5 升级数据包',
    0xC6: '0xC6 请求下一包', 0xC7: '0xC7 固件发送完成',
    0xC8: '0xC8 取消升级', 0xC9: '0xC9 BMS升级进度',
    0xD0: '0xD0 SOX调试流控制', 0xD1: '0xD1 SOX流控制应答',
    0xD2: '0xD2 HPPC标定控制', 0xD3: '0xD3 HPPC标定应答',
    0xD4: '0xD4 系统健康监控', 0xD5: '0xD5 健康监控应答',
    0xD6: '0xD6 电芯均衡调试', 0xD7: '0xD7 均衡调试应答',
    0xD8: '0xD8 SOX主动遥测', 0xEE: '0xEE 调试绘图上报',
}

DEV_STATE_CN = {0: '丢失', 1: '初始化', 2: '关闭中', 3: '关闭', 4: '错误',
                5: '启动中', 6: '工作', 7: '升级模式', 8: '工程模式'}
IO_STATE_CN = {0: '关闭中', 1: '关闭', 2: '保护', 3: '错误', 4: '启动中', 5: '工作'}


class BaikuSimulatorEngine:
    def __init__(self, profile: Optional[DeviceProfile] = None,
                 device: Optional[VirtualDeviceState] = None):
        self.device = device or VirtualDeviceState()
        self.profile = profile or DeviceProfile()
        self.log_callback: Optional[Callable[[str, str, str, str], None]] = None
        self.cmd_stats: Dict[int, int] = {}
        self.lock = threading.RLock()
        self.handler = None
        self._build()

    # ------------------------------------------------------------------
    def _build(self):
        self.decoder = BaikuStreamDecoder(accepted_addrs=set(self.profile.rx_addrs))
        tag = {'v1': '1', 'v1.1': '1.1', 'v2': '2', 'v2.1': '2.1', 'v3': '3'}[self.profile.version]
        sw_ver = f'{self.profile.model}_Ver_{tag}'
        hw_ver = f'{self.profile.model}_HW_1_0'
        if self.profile.device == DEVICE_HOST:
            self.device.main_sw_ver = sw_ver
            self.device.main_hw_ver = hw_ver
        elif self.profile.device == DEVICE_BMS:
            self.device.bms_sw_ver = sw_ver
            self.device.bms_hw_ver = hw_ver
        else:
            self.device.mppt_sw_ver = sw_ver
        self.mem = MemStore(self.device, self.profile)
        self.bms_mem = MemStore(self.device, build_profile(DEVICE_BMS, 'v3'))
        self.ota = OtaManager(self.device, self.profile)
        self.log = LogManager(self.device, self.profile)
        self.health = HealthManager(self.device, self.profile)
        self.sox = SoxManager(self.device, self.profile)
        self.calib = CalibManager(self.device, self.profile, sox=self.sox)
        self.balance = BalanceManager(self.device, self.profile, calib=self.calib)
        self.handler = None
        if self.profile.device == DEVICE_HOST:
            self.handler = HostHandler(self.device, self.profile, self.mem,
                                       self.ota, self.log, self.health, self.bms_mem)
        elif self.profile.device == DEVICE_BMS and self.profile.version in ('v1', 'v2', 'v3'):
            self.handler = BmsHandler(self.device, self.profile, self.mem, self.ota,
                                      self.log, self.health, self.sox, self.calib,
                                      self.balance)
        elif self.profile.device == DEVICE_MPPT and self.profile.version == 'v1':
            self.handler = MpptHandler(self.device, self.profile, ota=self.ota)

    def set_profile(self, profile: DeviceProfile):
        with self.lock:
            self.profile = profile
            self.device.sys_state = DevState.WORK
            self._build()
        self._log('SYS', '', 'Profile 切换', profile.describe())

    @property
    def supported(self) -> bool:
        return self.handler is not None

    # ------------------------------------------------------------------
    def process_incoming_bytes(self, data: bytes) -> List[bytes]:
        out: List[bytes] = []
        logs: List[tuple] = []
        with self.lock:
            for req in self.decoder.feed(data):
                self.cmd_stats[req.cmd] = self.cmd_stats.get(req.cmd, 0) + 1
                self.device.tick()
                logs.append(('RX', req.encode().hex(' ').upper(),
                             CMD_NAME_MAP.get(req.cmd, f'0x{req.cmd:02X} 未知指令'),
                             self._summarize_req(req)))

                if self.handler is None:
                    continue
                for reply in self.handler.handle(req):
                    pkts, entry = self._emit(reply, direction='TX')
                    out.extend(pkts)
                    logs.append(entry)
        for entry in logs:
            self._log(*entry)
        return out

    def poll_async_packets(self, now: Optional[float] = None) -> List[bytes]:
        now = time.monotonic() if now is None else now
        out: List[bytes] = []
        logs: List[tuple] = []
        with self.lock:
            if self.handler is None:
                return []
            for reply in self.handler.poll(now):
                pkts, entry = self._emit(reply, direction='PUSH')
                out.extend(pkts)
                logs.append(entry)
        for entry in logs:
            self._log(*entry)
        return out

    def _emit(self, reply, direction: str = 'TX'):
        if isinstance(reply, RawBytesPacket):
            entry = ('PUSH', reply.data.hex(' ').upper(), '0xB2 错误日志', '原始文本流')
            return [reply.encode()], entry
        cmd, payload, sn = reply
        addr = self.profile.ota_addr if 0xC0 <= cmd <= 0xC9 else self.profile.tx_addr
        frame = BaikuFrame(addr=addr, cmd=cmd, sn=sn, payload=payload)
        raw = frame.encode()
        entry = (direction, raw.hex(' ').upper(),
                 CMD_NAME_MAP.get(cmd, f'0x{cmd:02X} 应答'),
                 self._summarize_resp(cmd, payload, sn))
        return [raw], entry

    def _log(self, direction: str, raw_hex: str, name: str, summary: str):
        if self.log_callback:
            self.log_callback(direction, raw_hex, name, summary)

    # ------------------------------------------------------------------
    def inject_fault(self, fault_type: str, enable: bool = True):
        with self.lock:
            self.device.inject_fault(fault_type, enable)

    def set_health_alarm(self, mask: int):
        with self.lock:
            self.health.inject_alarm(mask)

    # ------------------------------------------------------------------
    def _summarize_req(self, f: BaikuFrame) -> str:
        p, cmd = f.payload, f.cmd
        try:
            if cmd == 0x01 and len(p) >= 2:
                return f'对象 0x{p[0]:02X} → {"开" if p[1] else "关"}'
            if cmd == 0x03 and len(p) >= 2:
                return f'偏移 {p[0]}，长度 {p[1]}'
            if cmd == 0x09 and p:
                if self.profile.device == DEVICE_MPPT:
                    return '电池遥测 64B'
                if self.profile.device == DEVICE_BMS:
                    if self.profile.version == 'v1':
                        return 'V1 BMS 66B'
                    if self.profile.version == 'v2':
                        return 'V2 BMS 65B'
                    return 'V1 65B' if p[0] == 0x00 else 'V2 56B'
                if self.profile.version == 'v1':
                    return 'V1 BMS 140B'
                if self.profile.version == 'v1.1':
                    return 'V1.1 BMS 57B'
                return '单包 65B' if p[0] == 0x01 else '主从 165B'
            if cmd == 0x40 and len(p) >= 3:
                return f'对象 {"MPPT" if p[0] == 0 else "DCAC"} → {int.from_bytes(p[1:3], "little")} W'
            if cmd == 0x44 and p:
                return f'校准对象 0x{p[0]:02X}'
            if cmd == 0x80 and self.profile.device == DEVICE_MPPT:
                return '读取版本与初始化信息'
            if cmd == 0x8C:
                return '读取电池保护记忆参数'
            if cmd == 0x40 and self.profile.device == DEVICE_MPPT and len(p) >= 2:
                return f'设置充电功率 {int.from_bytes(p[:2], "little")} W'
            if cmd in (0x80, 0x82) and len(p) >= 3:
                return f'模块 0x{p[0]:02X} 对象 0x{p[1]:02X} 项目 0x{p[2]:02X}（{len(p) - 3}B 数据）'
            if cmd == 0x84 and len(p) >= 5:
                return f'区 {p[0]} → 掩码 0x{int.from_bytes(p[1:5], "little"):08X}'
            if cmd == 0x88 and len(p) >= 5:
                return f'对象 0x{p[0]:02X} 指令 0x{int.from_bytes(p[1:5], "little"):08X}'
            if cmd == 0xB4 and len(p) >= 2:
                return f'条数 {int.from_bytes(p[:2], "little")}'
            if cmd == 0xB6 and len(p) >= 2:
                return f'槽号 {int.from_bytes(p[:2], "little")}'
            if cmd == 0xC2 and len(p) >= 3:
                return f'协议 {p[0]}，总包数 {int.from_bytes(p[1:3], "little")}'
            if cmd == 0xC5:
                return f'SN={f.sn}，数据 {len(p)} B'
            if cmd == 0xD4 and p:
                return f'子命令 0x{p[0]:02X}'
        except Exception:
            pass
        return f'载荷 {len(p)} B'

    def _summarize_resp(self, cmd: int, p: bytes, sn: int = 0) -> str:
        try:
            if self.profile.device == DEVICE_BMS:
                text = self._summarize_bms(cmd, p)
                if text:
                    return text
            if self.profile.device == DEVICE_MPPT:
                text = self._summarize_mppt(cmd, p)
                if text:
                    return text
            if cmd == 0x08 and len(p) == 14:
                _, v, i, chg, dsg, usb, led, dis, dc, chg_st, mppt, soc = struct.unpack('<BHhBBBBBBBBB', p)
                return (f'{v / 100:.2f}V {i / 100:+.2f}A SOC={soc}% 许可充/放={chg}/{dsg} | '
                        f'逆变放={IO_STATE_CN.get(dis, dis)} 逆变充={IO_STATE_CN.get(chg_st, chg_st)} '
                        f'光伏={DEV_STATE_CN.get(mppt, mppt)}')
            if cmd == 0x0A and len(p) == 140:
                _, work, err, _, _, tmax, tmin = struct.unpack('<BBIIIhh', p[:18])
                soc = int.from_bytes(p[20:22], 'little')
                return (f'V1 BMS 工作={work} SOC={soc}% 温度={tmin}~{tmax}℃ '
                        f'错误=0x{err:08X} 长度=140B')
            if cmd == 0x0A and len(p) == 57:
                work, perm = p[5], p[6]
                soc = int.from_bytes(p[15:17], 'little')
                curr = int.from_bytes(p[17:19], 'little', signed=True)
                return f'V1.1 BMS 工作={work} 许可=0x{perm:02X} SOC={soc}% 总流={curr / 100:+.2f}A'
            if cmd == 0x0A and len(p) in (65, 165):
                dev, err64, work, perm, _, _, tmax, tmin = struct.unpack('<BQBBHHhh', p[:19])
                soc, curr = struct.unpack('<Hh', p[19:23])
                return (f'BMS={DEV_STATE_CN.get(dev, dev)} SOC={soc}% 总流={curr / 100:+.2f}A '
                        f'温度={tmin}~{tmax}℃ 错误=0x{err64:016X} 长度={len(p)}B')
            if cmd == 0x0C and len(p) == 67:
                div = 100.0 if self.profile.version == 'v1.1' else 10.0
                in_v, in_i, in_p = struct.unpack('<HHH', p[15:21])
                out_v, out_i, out_p = struct.unpack('<HHH', p[25:31])
                return (f'AC入 {in_v / 10:.1f}V/{in_i / div:.2f}A/{in_p}W | '
                        f'AC出 {out_v / 10:.1f}V/{out_i / div:.2f}A/{out_p}W')
            if cmd == 0x0C and len(p) == 64:
                in_v, in_i, in_p = struct.unpack('<HHH', p[20:26])
                return f'V1 DCAC AC入 {in_v}V/{in_i / 10:.1f}A/{in_p}W'
            if cmd == 0x0E and len(p) == 44:
                in_v, in_i, in_p, out_v, out_i = struct.unpack('<HHHHH', p[18:28])
                return (f'PV {in_v / 10:.1f}V/{in_i / 100:.2f}A/{in_p / 10:.1f}W → '
                        f'电池 {out_v / 10:.1f}V/{out_i / 100:.2f}A')
            if cmd == 0x10 and len(p) in (15, 19):
                st, err, _, _, in_v, in_i, out_p = struct.unpack('<BHHHHHH', p[:13])
                return f'USB {DEV_STATE_CN.get(st, st)} 入 {in_v / 10:.1f}V/{in_i / 10:.1f}A 出 {out_p}W'
            if cmd == 0x12 and len(p) == 18:
                out_v, out_i, out_p = struct.unpack('<HHH', p[6:12])
                return f'DC {out_v / 10:.1f}V/{out_i / 10:.1f}A/{out_p}W'
            if cmd == 0x14 and len(p) == 41:
                err, perm, init = struct.unpack('<HBH', p[1:6])
                out_p, in_p = struct.unpack('<HH', p[27:31])
                return f'整机入 {in_p}W 出 {out_p}W 错误=0x{err:04X} 许可={perm} 初始化=0x{init:04X}'
            if cmd == 0x02 and len(p) == 2:
                return f'对象 0x{p[0]:02X} → 状态 {p[1]}'
            if cmd == 0x04:
                return '模块状态 ' + ' '.join(str(b) for b in p)
            if cmd == 0x41 and len(p) == 3:
                return f'对象 {p[0]} → {int.from_bytes(p[1:3], "little")} W'
            if cmd == 0x45:
                return '校准结果 ' + p.hex().upper()
            if cmd == 0x81:
                return f'寻址头 {p[:3].hex().upper()} + {len(p) - 3}B 数据'
            if cmd == 0x83 and p:
                ok_byte = 0x01 if (self.profile.device == DEVICE_BMS and self.profile.version == 'v3') else 0x00
                return '写入成功' if p[0] == ok_byte else f'写入失败 0x{p[0]:02X}'
            if cmd == 0x85:
                return '设置成功' if p == b'\x00' else '设置失败'
            if cmd == 0x87 and len(p) == 5:
                return f'区 {p[0]} 掩码 0x{int.from_bytes(p[1:5], "little"):08X}'
            if cmd == 0x89:
                return '成功' if p == b'\x00' else '失败'
            if cmd == 0x8B:
                return {0: '已解锁', 1: '仍锁定', 0xFE: '钥匙错误'}.get(p[0], str(p[0]))
            if cmd == 0xB5:
                return '日志结束' if not p else f'日志记录 #{int.from_bytes(p[:4], "little")}'
            if cmd == 0xB7 and len(p) == 49:
                return f'槽 {int.from_bytes(p[1:3], "little")} 结果={p[0]}'
            if cmd == 0xB9:
                return {0: '重置成功', 1: '重置中', 2: 'EEPROM失败', 3: '未就绪'}.get(p[0], str(p[0]))
            if cmd == 0xC3 and len(p) == 3:
                return f'协议 {p[0]}，总包数 {int.from_bytes(p[1:3], "little")}'
            if cmd == 0xC4:
                return '请求开始/重发'
            if cmd == 0xC6:
                return f'请求下一包，期望 SN={sn}'
            if cmd == 0xC9 and len(p) == 4:
                rec, total = struct.unpack('<HH', p)
                return f'BMS 升级进度 {rec}/{total}'
            if cmd == 0xD5 and p:
                names = {0: '能力', 1: '摘要', 2: '任务', 3: '队列', 4: '清锁存'}
                return f'{names.get(p[0], "健康")} {len(p)}B'
        except Exception:
            pass
        return f'{len(p)} B'

    def _summarize_bms(self, cmd: int, p: bytes):
        try:
            if cmd == 0x08 and len(p) == 20:
                volt, curr = struct.unpack('<Hh', p[2:6])
                return f'V1 概览 {volt / 100:.2f}V {curr / 100:+.2f}A SOC={p[15]}% 并机={p[1]}'
            if cmd == 0x08 and len(p) == 21:
                volt, curr = struct.unpack('<Hh', p[2:6])
                soc = p[15]
                return (f'{volt / 100:.2f}V {curr / 100:+.2f}A SOC={soc}% '
                        f'充/放许可={p[13]}/{p[14]} 容量={struct.unpack("<f", p[16:20])[0] / 10:.1f}Ah')
            if cmd == 0x08 and len(p) in (37, 137):
                soc, curr = struct.unpack('<Hh', p[1:5])
                return f'类型 0x{p[0]:02X} SOC={soc}% 总流={curr / 100:+.2f}A 在线={p[13]}'
            if cmd == 0x0A and len(p) == 66:
                work, perm = p[1], p[8]
                volt, curr = struct.unpack('<Hh', p[13:17])
                soc = int.from_bytes(p[21:23], 'little')
                return (f'V1 {volt / 100:.2f}V {curr / 100:+.2f}A SOC={soc}% '
                        f'工作={work} 许可=0x{perm:02X} 通道={p[0]}')
            if cmd == 0x0A and len(p) == 65 and self.profile.version == 'v2':
                work, perm = p[0], p[5]
                volt, curr = struct.unpack('<Hh', p[10:14])
                soc = int.from_bytes(p[18:20], 'little')
                return (f'V2 {volt / 100:.2f}V {curr / 100:+.2f}A SOC={soc}% '
                        f'工作={work} 许可=0x{perm:02X}')
            if cmd == 0x0A and len(p) == 65:
                work, err, perm = struct.unpack('<BIB', p[:6])
                volt, curr = struct.unpack('<Hh', p[10:14])
                soc = int.from_bytes(p[18:20], 'little')
                return (f'V1 工作={work} {volt / 100:.2f}V {curr / 100:+.2f}A SOC={soc}% '
                        f'许可={perm} 错误=0x{err:08X}')
            if cmd == 0x0A and len(p) == 56:
                work, bat, perm = struct.unpack('<BBB', p[1:4])
                err, = struct.unpack('<I', p[4:8])
                volt, curr = struct.unpack('<Hh', p[8:12])
                soc = int.from_bytes(p[24:26], 'little')
                return (f'V2 工作={work} 电池={bat} {volt / 100:.2f}V {curr / 100:+.2f}A '
                        f'SOC={soc}% 许可={perm} 错误=0x{err:08X}')
            if cmd == 0x0E and len(p) == 26:
                in_v, in_i, in_p = struct.unpack('<3h', p[:6])
                return f'V1 内置MPPT {in_v / 100:.2f}V/{in_i / 100:.2f}A/{in_p}W'
            if cmd == 0x41 and len(p) == 2:
                return f'充电功率 {int.from_bytes(p, "little")} W'
            if cmd == 0x0E and len(p) == 29:
                in_v, in_i, in_p = struct.unpack('<HHH', p[3:9])
                return f'内置MPPT {in_v / 10:.1f}V/{in_i / 100:.2f}A/{in_p / 10:.1f}W'
            if cmd == 0x14 and len(p) == 47:
                return f'V1 系统 初始化=0x{int.from_bytes(p[20:22], "little"):04X} 状态={p[25]}'
            if cmd == 0x14 and len(p) == 32:
                return (f'V1 S 系统 初始化=0x{int.from_bytes(p[16:18], "little"):04X} '
                        f'状态={p[21]}')
            if cmd == 0x14 and len(p) == 52:
                err, perm, init = struct.unpack('<HBH', p[1:6])
                return f'系统错误=0x{err:04X} 许可=0x{perm:02X} 初始化=0x{init:04X}'
            if cmd == 0x18 and len(p) == 21 and self.profile.version == 'v1':
                return f'V1 S 并机 工作={p[0]} 目标ID={p[9]} 设备状态={p[10]}'
            if cmd == 0x18 and len(p) == 17:
                return f'V2 S 并机 设备状态={p[0]} 工作={p[1]} 目标ID={p[2]}'
            if cmd == 0x18 and len(p) >= 24 and self.profile.version == 'v1':
                return f'V1 并机 状态={p[0]} 模式={p[1]} 在线={p[10]}'
            if cmd == 0x18 and len(p) >= 19:
                return f'并机 状态={p[0]} 工作={p[1]} 模式={p[2]} 在线={p[4]}'
            if cmd == 0x1A and len(p) == 37:
                return f'记录 状态=0x{p[0]:02X} SOC={p[13]}% 电压={int.from_bytes(p[15:17], "little") / 100:.2f}V'
            if cmd == 0x1C and len(p) == 52:
                return (f'V1 AFE 总压={int.from_bytes(p[0:2], "little") / 100:.2f}V '
                        f'总流={struct.unpack("<h", p[2:4])[0] / 100:+.2f}A')
            if cmd == 0x1C and len(p) == 57:
                return (f'AFE 状态=0x{p[0]:02X} 错误=0x{int.from_bytes(p[1:3], "little"):04X} '
                        f'总压={int.from_bytes(p[5:7], "little") / 100:.2f}V')
            if cmd == 0x1E and len(p) == 78:
                return f'AFE 寄存器镜像 均衡=0x{int.from_bytes(p[27:29], "little"):04X}'
            if cmd == 0xB1 and len(p) in (17, 27):
                return f'测试参数 {len(p)}B 系统错误=0x{int.from_bytes(p[10:12], "little"):04X}'
            if cmd == 0xD1 and len(p) == 4:
                return f'SOX 操作 0x{p[0]:02X} 结果={p[1] if p[1] < 128 else p[1] - 256} 信息=0x{int.from_bytes(p[2:4], "little"):04X}'
            if cmd == 0xD3 and len(p) == 4:
                return f'HPPC 操作 0x{p[0]:02X} 结果={p[1] if p[1] < 128 else p[1] - 256} 状态=0x{int.from_bytes(p[2:4], "little"):04X}'
            if cmd == 0xD5 and p:
                return f'健康 子命令 0x{p[0]:02X} {len(p)}B'
            if cmd == 0xD7:
                return f'均衡 子命令 0x{p[0]:02X} {len(p)}B'
            if cmd == 0xD8 and len(p) >= 16:
                return f'SOX 遥测 类型=0x{p[1]:02X} 序号={int.from_bytes(p[4:6], "little")}'
        except Exception:
            return None
        return None

    def _summarize_mppt(self, cmd: int, p: bytes):
        try:
            if cmd == 0x08 and len(p) == 20:
                volt, curr = struct.unpack('<Hh', p[2:6])
                soc = p[15]
                return (f'{volt / 100:.2f}V {curr / 100:+.2f}A SOC={soc}% '
                        f'剩余/满电={int.from_bytes(p[16:18], "little") / 10:.1f}/'
                        f'{int.from_bytes(p[18:20], "little") / 10:.1f}Ah')
            if cmd == 0x0A and len(p) == 64:
                volt, curr = struct.unpack('<Hh', p[13:17])
                soc = int.from_bytes(p[21:23], "little")
                return (f'电池 {volt / 100:.2f}V {curr / 100:+.2f}A SOC={soc}% '
                        f'循环={int.from_bytes(p[32:34], "little")} 通道={p[0]}')
            if cmd == 0x0E and len(p) == 26:
                in_v, in_i, in_p, out_v, out_i, out_p = struct.unpack('<6h', p[:12])
                return (f'PV {in_v / 100:.2f}V/{in_i / 100:.2f}A/{in_p}W → '
                        f'{out_v / 100:.2f}V/{out_i / 100:.2f}A/{out_p}W '
                        f'PCB={struct.unpack("<h", p[12:14])[0]}℃')
            if cmd == 0x14 and len(p) == 51:
                out_p, in_p = struct.unpack('<HH', p[14:18])
                return f'整机入 {in_p}W 出 {out_p}W 状态={p[25]}'
            if cmd == 0x41 and len(p) == 2:
                return f'充电功率 {int.from_bytes(p, "little")} W'
            if cmd == 0x81 and len(p) == 111:
                ver = p[1:33].split(b'\x00')[0].decode('ascii', 'ignore')
                return f'版本 {ver}'
            if cmd == 0x8D and len(p) == 48:
                return f'保护参数 48B 过压={int.from_bytes(p[0:2], "little")}mV'
            if cmd == 0xB1 and len(p) == 25:
                return (f'测试参数 温度={struct.unpack("<h", p[0:2])[0]}~'
                        f'{struct.unpack("<h", p[2:4])[0]}℃ 单体='
                        f'{int.from_bytes(p[4:6], "little")}~{int.from_bytes(p[6:8], "little")}mV')
            if cmd == 0xEE and len(p) == 16:
                return '绘图 ' + '/'.join(f'{v:.2f}' for v in struct.unpack('<4f', p))
        except Exception:
            return None
        return None

    # ------------------------------------------------------------------
    def snapshot(self) -> Dict[str, object]:
        with self.lock:
            return {
                'profile': self.profile.describe(),
                'supported': self.supported,
                'cmd_stats': dict(self.cmd_stats),
                'resync': self.decoder.resync_count,
                'log_used': self.log.used_slots(),
                'ota': self.ota.progress(),
            }
