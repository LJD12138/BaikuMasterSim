# -*- coding: utf-8 -*-
"""
mem_store.py - 记忆参数仓库（0x80~0x83 三级寻址）

按 (模块, 对象, 项目) 建立结构体表，读路径生成动态数据，写路径做
"长度一致 + 只读拦截 + 范围校验"，返回 MemParamErr_E。
当前实现 Host V2 / V2.1 的 11 项本地参数；BMS / MPPT 项按同一接口扩展。
"""

from __future__ import annotations

import struct
from typing import Callable, Dict, Optional, Tuple

from ..protocol.common import MemParamErr, pack_char_array, pack_version_string_fixed

Key = Tuple[int, int, int]


class MemItem:
    __slots__ = ('length', 'writable', 'data', 'packer', 'validator', 'on_write')

    def __init__(self, length: Optional[int], writable: bool,
                 packer: Optional[Callable[[], bytes]] = None,
                 validator: Optional[Callable[[bytes], bool]] = None,
                 on_write: Optional[Callable[[bytes], None]] = None):
        self.length = length            # None 表示动态长度（只读版本串）
        self.writable = writable
        self.data = b''
        self.packer = packer
        self.validator = validator
        self.on_write = on_write


class MemStore:
    def __init__(self, device, profile):
        self.device = device
        self.profile = profile
        self.items: Dict[Key, MemItem] = {}
        self._build()

    # ------------------------------------------------------------------
    def _build(self):
        d = self.device
        if self.profile.device == 'bms':
            if self.profile.version == 'v3':
                self._build_bms()
            elif self.profile.version == 'v2':
                self._build_bms_v2()
            return                       # BMS 无模块 0x01 项
        if self.profile.device != 'host' or self.profile.version not in ('v2', 'v2.1'):
            return                       # V1/V1.1 与 MPPT 的 0x80 走独立打包
        fixed = self._add_fixed
        fixed((0x01, 0x00, 0x00), 8, True,
              struct.pack('<BBbHHB', 0, 60, -10, 0, 420, 0))          # SysMemParam_T
        fixed((0x01, 0x00, 0x01), None, False,
              packer=lambda: self._host_ver_string())                  # 版本串（只读）
        fixed((0x01, 0x00, 0x02), 108, False, packer=self._boot_mem_param)  # BootMemParam_T
        fixed((0x01, 0x00, 0x03), 112, False, packer=self._app_ver_param)   # AppVerAndParam_T
        fixed((0x01, 0x01, 0x00), 10, True,
              struct.pack('<bbbbHHH', 55, 60, 0, -20, 588, 400, 574))  # BmsMemParam_T
        fixed((0x01, 0x01, 0x01), None, False,
              packer=lambda: self._bms_ver_string())
        fixed((0x01, 0x02, 0x00), 25, True, self._dcac_mem_param(),
              on_write=self._apply_dcac_mem)                           # DcacMemParam_T
        fixed((0x01, 0x02, 0x01), 8, False,
              packer=lambda: struct.pack('<HHHH', d.dcac_sw_ver, d.dcac_sw_ver2,
                                         d.dcac_ac_ver, d.dcac_ac_ver2))    # DcacVerInfo_T
        fixed((0x01, 0x03, 0x00), 11, True,
              struct.pack('<bHHHHH', 65, 0, 600, 150, 2000, d.mppt_in_pwr_rating * 10),
              on_write=self._apply_mppt_mem)                           # MpptMemParam_T
        fixed((0x01, 0x04, 0x00), 9, True,
              struct.pack('<HHHHb', 0, 140, 100, 100, 60))             # UsbMemParam_T
        fixed((0x01, 0x05, 0x00), 4, True,
              struct.pack('<BBH', 0x8C, 0x88, 300))                    # DispMemParam_T

    # ------------------------------------------------------------------
    def _build_bms(self):
        """模块 0x02 的 12 项（02_BMS分册_V3 §14.1）"""
        d = self.device
        add = self._add_fixed
        add((0x02, 0x00, 0x00), 9, True,
            struct.pack('<HbbHHB', 0, 60, -10, 420, 0,
                        1 if d.log_lock else 0),
            on_write=self._apply_bms_sys_mem)                           # SysMemParam_T
        add((0x02, 0x00, 0x01), None, False, packer=self._bms_ver_string)
        add((0x02, 0x00, 0x02), 108, False, packer=self._boot_mem_param)
        add((0x02, 0x00, 0x03), 112, False, packer=self._app_ver_param)
        add((0x02, 0x01, 0x00), 48, True, self._bms_mem_param())        # BmsMemParam_T
        add((0x02, 0x06, 0x00), 89, True, self._afe_mem_param())        # AfeMemParam_T
        add((0x02, 0x07, 0x00), 22, True,
            struct.pack('<11H', 3650, 3450, 10, 2500, 2800, 10, 500, 3400, 300, 2900, 300))
        add((0x02, 0x07, 0x01), 213, False, packer=self._algo_fast_nv)
        add((0x02, 0x07, 0x02), 192, False, packer=self._algo_slow_nv_front)
        add((0x02, 0x07, 0x03), 156, False, packer=self._algo_slow_nv_rear)
        add((0x02, 0x07, 0x04), 16, False,
            struct.pack('<BBBBIIHH', 0, 0, 1, 0x01, 120, 118, 30, 60))
        add((0x02, 0x08, 0x00), 240, False, packer=self._para_slots)

    def _build_bms_v2(self):
        """BMS V2 仅暴露 3 项（版本 / Display 60B / AFE 89B）"""
        add = self._add_fixed
        add((0x02, 0x00, 0x01), None, False, packer=self._bms_ver_string)
        add((0x02, 0x05, 0x01), 60, True, self._disp_mem_v2())
        add((0x02, 0x07, 0x01), 89, False, self._afe_mem_param())

    def _disp_mem_v2(self) -> bytes:
        d = self.device
        return (struct.pack('<BBH', 0x8C, 0x88, 300) +
                struct.pack('<BBH', 0x8C, 0x88, 300) +
                struct.pack('<HHbbHHHH', 0, 1800, 60, -10, 588, 400, 420, 0) +
                struct.pack('<HHHH', 2200, 2600, 1800, 2000) +
                struct.pack('<HHHH', 2400, 3000, 0, 0) +
                struct.pack('<HHHH', 0, 0, 0, 0) +
                struct.pack('<HHH', 0, 0, 0) +
                struct.pack('<HHHH', int(d.full_cap_ah * 10), 0, 0, 0))

    def _bms_mem_param(self) -> bytes:
        return (struct.pack('<6H', 3650, 3450, 10, 2500, 2800, 10) +
                struct.pack('<bbH', 60, 55, 10) + struct.pack('<bbH', 0, 5, 10) +
                struct.pack('<bbH', 65, 60, 10) + struct.pack('<bbH', -5, 0, 10) +
                struct.pack('<bbH', 60, 55, 10) + struct.pack('<bbH', 0, 5, 10) +
                struct.pack('<3H', 120, 100, 10) + struct.pack('<hhH', -150, -120, 10))

    def _afe_mem_param(self) -> bytes:
        return (bytes([0x00, 0x00, 0x00]) +
                struct.pack('<8H', 3650, 3450, 10, 2500, 2800, 10, 3400, 30) +
                struct.pack('<bbH', 60, 55, 100) + struct.pack('<bbH', 0, 5, 100) +
                struct.pack('<bbH', 65, 60, 100) + struct.pack('<bbH', -5, 0, 100) +
                struct.pack('<8H', 200, 10, 300, 10, 500, 20, 200, 10) +
                struct.pack('<16H', *([0] * 16)) +
                struct.pack('<hhH', 0, 0, 16))

    def _algo_fast_nv(self) -> bytes:
        d = self.device
        cells_q = b''.join(struct.pack('<q', int(d.full_cap_ah * 36000)) for _ in range(16))
        hyst = b''.join(struct.pack('<f', 0.0) for _ in range(16))
        return (cells_q + hyst +
                struct.pack('<fIII', float(d.soc), 3600, 118, 600) +
                struct.pack('<HHB', 0xFFFF, 0xFFFF, 0x01))

    def _algo_slow_nv_front(self) -> bytes:
        d = self.device
        cap = b''.join(struct.pack('<I', int(d.full_cap_ah * 1000)) for _ in range(16))
        rnorm = b''.join(struct.pack('<f', 1.0) for _ in range(16))
        cum = b''.join(struct.pack('<I', 0) for _ in range(16))
        return cap + rnorm + cum

    def _algo_slow_nv_rear(self) -> bytes:
        d = self.device
        bal = b''.join(struct.pack('<I', 0) for _ in range(16))
        cap_age = b''.join(struct.pack('<H', d.cycle_cnt) for _ in range(16))
        r_age = b''.join(struct.pack('<H', d.cycle_cnt) for _ in range(16))
        return (bal + cap_age + r_age +
                struct.pack('<IIfIIHHHH', d.cycle_cnt, int(d.full_cap_ah * 1000), 0.0,
                            0, 0, d.cycle_cnt, 0, 0xFFFF, 0xFFFF))

    def _para_slots(self) -> bytes:
        from ..protocol.common import calc_crc16_modbus
        out = b''
        for slot in self.device.para_slots[:15]:
            body = bytes([0xAA if slot.online else 0x00]) + bytes(slot.uid) + b'\x00'
            out += body + struct.pack('<H', calc_crc16_modbus(body))
        return out

    def _add_fixed(self, key: Key, length, writable, data_or_packer=None, packer=None,
                   on_write=None):
        if packer is not None or callable(data_or_packer):
            item = MemItem(length, writable, packer=packer or data_or_packer, on_write=on_write)
        else:
            item = MemItem(length, writable, on_write=on_write)
            item.data = bytes(data_or_packer)
        self.items[key] = item

    def _apply_dcac_mem(self, data: bytes):
        self.device.dcac_in_pwr_rating = int.from_bytes(data[10:12], 'little')
        freq_sel = int.from_bytes(data[22:24], 'little')
        if freq_sel in (0, 1):
            self.device.ac_out_freq = 600 if freq_sel == 1 else 500

    def _apply_mppt_mem(self, data: bytes):
        # MpptMemParam_T 偏移 9~10 为 0.1W 单位
        self.device.mppt_in_pwr_rating = int.from_bytes(data[9:11], 'little') // 10

    def _apply_bms_sys_mem(self, data: bytes):
        self.device.log_lock = bool(data[8])

    # ------------------------------------------------------------------
    def _host_ver_string(self) -> bytes:
        d = self.device
        if self.profile.version == 'v2.1':
            return pack_version_string_fixed(d.main_sw_ver, d.main_hw_ver, 32, 16)
        return (d.main_sw_ver.encode('ascii', 'ignore') + b'\x00\r\n\x00' +
                d.main_hw_ver.encode('ascii', 'ignore') + b'\x00\r\n\x00')

    def _bms_ver_string(self) -> bytes:
        d = self.device
        return (d.bms_sw_ver.encode('ascii', 'ignore') + b'\x00\r\n\x00' +
                d.bms_hw_ver.encode('ascii', 'ignore') + b'\x00\r\n\x00')

    def _boot_mem_param(self) -> bytes:
        d = self.device
        ver = d.bms_sw_ver if self.profile.device == 'bms' else d.main_sw_ver
        return (pack_char_array(ver, 32) + pack_char_array(d.build_date, 32) +
                pack_char_array(d.build_time, 32) + struct.pack('<IIB3x', 0, 2, 0))

    def _app_ver_param(self) -> bytes:
        d = self.device
        ver = d.bms_sw_ver if self.profile.device == 'bms' else d.main_sw_ver
        return (pack_char_array(ver, 32) + pack_char_array(d.build_date, 32) +
                pack_char_array(d.build_time, 32) + struct.pack('<HH', 0xAAAA, 0x0100) +
                b''.join(struct.pack('<H', w) for w in d.uid_words))

    def _dcac_mem_param(self) -> bytes:
        d = self.device
        return struct.pack('<HHHHHHHHHHHHb', 0, 420, 2200, 2600, 1800,
                           d.dcac_in_pwr_rating, 0, 100, 2400, 3000, 0, 0, 60)

    # ------------------------------------------------------------------
    def read(self, module: int, obj: int, item: int) -> Optional[bytes]:
        it = self.items.get((module, obj, item))
        if it is None:
            return None
        return it.packer() if it.packer else bytes(it.data)

    def write(self, module: int, obj: int, item: int, data: bytes) -> int:
        it = self.items.get((module, obj, item))
        if it is None:
            return MemParamErr.NOT_DEFINED
        if not it.writable or it.length is None:
            return MemParamErr.NOT_DEFINED
        if len(data) != it.length:
            return MemParamErr.LEN_MISMATCH
        if it.validator and not it.validator(data):
            return MemParamErr.VALIDATE_FAIL
        it.data = bytes(data)
        if it.on_write:
            it.on_write(it.data)
        return MemParamErr.OK

    def supports(self, module: int, obj: int, item: int) -> bool:
        return (module, obj, item) in self.items

    def keys(self):
        return sorted(self.items.keys())
