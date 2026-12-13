# -*- coding: utf-8 -*-
"""
profile.py - 设备角色 × 协议版本 × 链路类型 的 Profile 配置

一次只模拟一个 Profile；解码器接收地址白名单与响应地址由 Profile 派生，
严格对齐《方案 §3.3 多设备 × 多版本 × 双链路地址路由规范》。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set, Tuple

from ..protocol.common import (
    ADDR_BMS, ADDR_BMS_V1_INTERNAL, ADDR_BMS_V1_SLAVE, ADDR_BMS_V2_SLAVE,
    ADDR_CONSOLE, ADDR_HOST, ADDR_MPPT,
)

DEVICE_HOST = 'host'
DEVICE_BMS = 'bms'
DEVICE_MPPT = 'mppt'

LINK_EXTERNAL = 'external'
LINK_INTERNAL = 'internal'

ROLE_MASTER = 'master'
ROLE_SLAVE = 'slave'

# 默认机型（用于版本串与 0x0A 从机槽位数）
DEFAULT_MODEL = {
    (DEVICE_HOST, 'v1'): 'G2403',
    (DEVICE_HOST, 'v1.1'): 'G2003_V1',
    (DEVICE_HOST, 'v2'): 'HS803_V2',
    (DEVICE_HOST, 'v2.1'): 'G2404',
    (DEVICE_BMS, 'v1'): 'BMS_16S_M_V1',
    (DEVICE_BMS, 'v2'): 'BMS_16S_M_V2',
    (DEVICE_BMS, 'v3'): 'BMS_16S_M_V3',
    (DEVICE_MPPT, 'v1'): 'MPPT_V1',
}


@dataclass
class DeviceProfile:
    device: str = DEVICE_HOST
    version: str = 'v2'
    role: str = ROLE_MASTER
    link: str = LINK_EXTERNAL
    model: str = ''
    ota_ver: str = 'v1.1'
    emulate_quirks: bool = False
    health_monitor_enabled: bool = True
    bal_dbg_enabled: bool = True
    mppt_accept_0x30: bool = False
    mppt_plot_enabled: bool = True

    # 运行期派生字段（由 __post_init__ 计算）
    rx_addrs: Set[int] = field(default_factory=set, compare=False)
    tx_addr: int = ADDR_CONSOLE
    ota_addr: int = ADDR_CONSOLE

    def __post_init__(self):
        if self.device == DEVICE_BMS and self.role == ROLE_SLAVE:
            if self.version == 'v3':
                raise ValueError('BMS V3 无 S 型从机')
            if self.link == LINK_INTERNAL:
                raise ValueError('BMS S 型从机无内部 Host 链路，仅支持外部链路')
        if not self.model:
            if self.device == DEVICE_BMS and self.role == ROLE_SLAVE:
                self.model = f'BMS_16S_S_{self.version.upper()}'
            else:
                self.model = DEFAULT_MODEL.get((self.device, self.version), 'UNKNOWN')
        self._derive_addrs()

    # ------------------------------------------------------------------
    def _derive_addrs(self):
        if self.device == DEVICE_HOST:
            # V1/V1.1 请求与应答均为 0xEF；V2/V2.1 请求 0x20、应答 0xEF
            self.rx_addrs = {ADDR_HOST} if self.version in ('v2', 'v2.1') else {ADDR_CONSOLE}
            self.tx_addr = ADDR_CONSOLE
            self.ota_addr = ADDR_CONSOLE
            return

        if self.device == DEVICE_MPPT:
            self.rx_addrs = {ADDR_CONSOLE}
            if self.mppt_accept_0x30:
                self.rx_addrs.add(ADDR_MPPT)
            self.tx_addr = ADDR_CONSOLE
            self.ota_addr = ADDR_CONSOLE
            return

        # BMS
        if self.link == LINK_INTERNAL:
            if self.version == 'v1':
                self.rx_addrs = {ADDR_BMS_V1_INTERNAL, ADDR_CONSOLE, ADDR_BMS_V1_SLAVE}
                self.tx_addr = ADDR_BMS_V1_INTERNAL
                self.ota_addr = ADDR_BMS_V1_INTERNAL
            else:
                self.rx_addrs = {ADDR_BMS}
                self.tx_addr = ADDR_HOST
                self.ota_addr = ADDR_HOST
            return

        if self.version == 'v1':
            if self.role == ROLE_SLAVE:
                self.rx_addrs = {ADDR_BMS_V1_SLAVE, ADDR_CONSOLE}
                self.tx_addr = ADDR_BMS_V1_SLAVE
                self.ota_addr = ADDR_BMS_V1_SLAVE
            else:
                self.rx_addrs = {ADDR_CONSOLE, ADDR_BMS_V1_SLAVE}
                self.tx_addr = ADDR_CONSOLE
                self.ota_addr = ADDR_CONSOLE
        elif self.version == 'v2':
            self.rx_addrs = {ADDR_BMS_V2_SLAVE} if self.role == ROLE_SLAVE else {ADDR_BMS}
            self.tx_addr = ADDR_CONSOLE
            self.ota_addr = ADDR_CONSOLE
        else:  # v3 仅有主机
            self.rx_addrs = {ADDR_BMS}
            self.tx_addr = ADDR_CONSOLE
            self.ota_addr = ADDR_CONSOLE

    # ------------------------------------------------------------------
    @property
    def is_host(self) -> bool:
        return self.device == DEVICE_HOST

    @property
    def is_bms(self) -> bool:
        return self.device == DEVICE_BMS

    @property
    def is_mppt(self) -> bool:
        return self.device == DEVICE_MPPT

    @property
    def is_internal(self) -> bool:
        return self.link == LINK_INTERNAL

    @property
    def rx_display(self) -> str:
        return '/'.join(f"0x{a:02X}" for a in sorted(self.rx_addrs))

    def describe(self) -> str:
        role = f" {self.role.upper()}" if self.is_bms and self.version in ('v1', 'v2') else ''
        link = '内部链路' if self.is_internal else '外部链路'
        return (f"{self.device.upper()} {self.version}{role} | {link} | "
                f"监听 {self.rx_display} → 应答 0x{self.tx_addr:02X}")

    def copy(self) -> 'DeviceProfile':
        return DeviceProfile(
            device=self.device, version=self.version, role=self.role, link=self.link,
            model=self.model, ota_ver=self.ota_ver, emulate_quirks=self.emulate_quirks,
            health_monitor_enabled=self.health_monitor_enabled,
            bal_dbg_enabled=self.bal_dbg_enabled, mppt_accept_0x30=self.mppt_accept_0x30,
            mppt_plot_enabled=self.mppt_plot_enabled,
        )


# ----------------------------------------------------------------------
# GUI / CLI 可选 Profile 组合（仅列出已实现的协议版本）
# ----------------------------------------------------------------------
VERSION_CHOICES: Dict[str, List[str]] = {
    DEVICE_HOST: ['v1', 'v1.1', 'v2', 'v2.1'],
    DEVICE_BMS: ['v1', 'v2', 'v3'],
    DEVICE_MPPT: ['v1'],
}


def build_profile(device: str, version: str, role: str = ROLE_MASTER,
                  link: str = LINK_EXTERNAL, **kwargs) -> DeviceProfile:
    return DeviceProfile(device=device, version=version, role=role, link=link, **kwargs)


def preset_profiles() -> List[Tuple[str, DeviceProfile]]:
    """供 GUI 下拉框使用的预置清单"""
    presets: List[Tuple[str, DeviceProfile]] = []
    for ver in VERSION_CHOICES[DEVICE_HOST]:
        p = build_profile(DEVICE_HOST, ver)
        presets.append((p.describe(), p))
    for ver in VERSION_CHOICES[DEVICE_BMS]:
        roles = [ROLE_MASTER] if ver == 'v3' else [ROLE_MASTER, ROLE_SLAVE]
        for role in roles:
            links = (LINK_EXTERNAL,) if role == ROLE_SLAVE else (LINK_EXTERNAL, LINK_INTERNAL)
            for link in links:
                p = build_profile(DEVICE_BMS, ver, role=role, link=link)
                presets.append((p.describe(), p))
    for ver in VERSION_CHOICES[DEVICE_MPPT]:
        p = build_profile(DEVICE_MPPT, ver)
        presets.append((p.describe(), p))
    return presets