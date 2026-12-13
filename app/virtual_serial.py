# -*- coding: utf-8 -*-
"""
virtual_serial.py - com0com 虚拟串口对管理（Windows）

职责：
  1. 检测本机 com0com（setupc.exe）
  2. 读取已有端口对 / 本机已占用 COM 号
  3. 自动选择空闲 COM 号并创建一对端口
  4. 把端口对持久化到 %APPDATA%\\BaikuMasterSim\\virtual_serial.json
  5. 下次启动优先复用已保存的端口对

注意：创建端口对需要管理员权限；com0com 安装包由用户放入 tools/com0com/。
"""

from __future__ import annotations

import ctypes
import json
import os
import re
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Set, Tuple

CONFIG_DIR = Path(os.environ.get('APPDATA', str(Path.home()))) / 'BaikuMasterSim'
CONFIG_PATH = CONFIG_DIR / 'virtual_serial.json'
INSTALLER_DIR = Path(__file__).resolve().parent.parent / 'tools' / 'com0com'


@dataclass
class VirtualPair:
    sim_port: str
    host_port: str
    created: bool = False


def is_windows() -> bool:
    return sys.platform == 'win32'


def find_setupc() -> Optional[Path]:
    for path in (Path(r'C:\Program Files (x86)\com0com\setupc.exe'),
                 Path(r'C:\Program Files\com0com\setupc.exe')):
        if path.exists():
            return path
    from shutil import which
    exe = which('setupc.exe') or which('setupc')
    return Path(exe) if exe else None


def find_bundled_installer() -> Optional[Path]:
    if not INSTALLER_DIR.exists():
        return None
    candidates = [p for p in sorted(INSTALLER_DIR.rglob('*.exe'))
                  if p.name.lower() != 'setupc.exe']
    if not candidates:
        return None
    if sys.maxsize > 2 ** 32:
        for path in candidates:
            name = path.name.lower()
            if 'x64' in name or 'amd64' in name:
                return path
    for path in candidates:
        name = path.name.lower()
        if 'x86' not in name and 'i386' not in name:
            return path
    return candidates[0]


def driver_running() -> bool:
    try:
        result = subprocess.run(['sc', 'query', 'com0com'], capture_output=True,
                                text=True, timeout=5,
                                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    except (OSError, subprocess.TimeoutExpired):
        return False
    return 'RUNNING' in result.stdout.upper()


def parse_pairs(text: str) -> List[Tuple[str, str]]:
    ports = {}
    for line in text.splitlines():
        match = re.search(r'(CNC[AB]\d+)\s+PortName=(COM\d+)', line)
        if match:
            ports[match.group(1)] = match.group(2)
    pairs = []
    for key, port in ports.items():
        if not key.startswith('CNCA'):
            continue
        other = ports.get('CNCB' + key[4:])
        if other:
            pairs.append((port, other))
    return pairs


def list_pairs(setupc: Optional[Path] = None) -> List[Tuple[str, str]]:
    setupc = setupc or find_setupc()
    if setupc is None:
        return []
    try:
        result = subprocess.run([str(setupc), 'list'], capture_output=True,
                                text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return []
    return parse_pairs(result.stdout)


def used_ports() -> Set[int]:
    if not is_windows():
        return set()
    import winreg
    ports: Set[int] = set()
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                            r'HARDWARE\DEVICEMAP\SERIALCOMM') as key:
            index = 0
            while True:
                try:
                    _, value, _ = winreg.EnumValue(key, index)
                except OSError:
                    break
                match = re.search(r'(\d+)$', str(value))
                if match:
                    ports.add(int(match.group(1)))
                index += 1
    except OSError:
        pass
    return ports


def pick_free_pair(used: Set[int], start: int = 20) -> Tuple[int, int]:
    number = start
    while number < 256:
        if number not in used and (number + 1) not in used:
            return number, number + 1
        number += 1
    raise RuntimeError('没有空闲的 COM 号可用')


def load_config(path: Path = CONFIG_PATH) -> Optional[VirtualPair]:
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
        return VirtualPair(data['sim_port'], data['host_port'])
    except (OSError, ValueError, KeyError):
        return None


def save_config(pair: VirtualPair, path: Path = CONFIG_PATH):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({'sim_port': pair.sim_port,
                                'host_port': pair.host_port},
                               ensure_ascii=False, indent=2), encoding='utf-8')


def ensure_pair() -> VirtualPair:
    if not is_windows():
        raise RuntimeError('虚拟串口仅支持 Windows')
    setupc = find_setupc()
    if setupc is None:
        installer = find_bundled_installer()
        if installer is not None:
            raise RuntimeError(f'未安装 com0com，请先运行 {installer} 完成安装'
                               f'（需要管理员权限），然后重试')
        raise RuntimeError('未安装 com0com，请把 signed 安装包放到 tools/com0com/ 后重试')
    if not driver_running():
        raise RuntimeError('com0com 驱动已安装但未加载（Win11 会拒绝旧版 SHA-1 签名驱动）。'
                           '请改用 TCP 模式，或安装 Win11 可用的虚拟串口驱动后使用串口模式')

    pairs = list_pairs(setupc)
    saved = load_config()
    if saved is not None:
        for left, right in pairs:
            if {left, right} == {saved.sim_port, saved.host_port}:
                return saved

    used = used_ports()
    for left_port, right_port in pairs:
        used.update({int(left_port[3:]), int(right_port[3:])})
    left, right = pick_free_pair(used)
    sim_port, host_port = f'COM{left}', f'COM{right}'
    _run_setupc_admin(setupc, ['install', f'PortName={sim_port}',
                               f'PortName={host_port}'])
    for _ in range(50):
        pairs = list_pairs(setupc)
        if any({a, b} == {sim_port, host_port} for a, b in pairs):
            pair = VirtualPair(sim_port, host_port, created=True)
            save_config(pair)
            return pair
        time.sleep(0.1)
    raise RuntimeError('com0com 端口对创建超时，请检查驱动是否安装成功')


def install_bundled() -> Path:
    """启动内置安装包（UAC），返回安装包路径；安装完成后需重新调用 ensure_pair。"""
    installer = find_bundled_installer()
    if installer is None:
        raise RuntimeError('tools/com0com/ 下未找到 com0com 安装包')
    if not is_windows():
        raise RuntimeError('com0com 仅支持 Windows')
    rc = ctypes.windll.shell32.ShellExecuteW(None, 'runas', str(installer), '',
                                             str(installer.parent), 1)
    if rc <= 32:
        raise RuntimeError('启动 com0com 安装程序失败')
    return installer


def _is_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def _run_setupc_admin(setupc: Path, args: List[str]):
    if _is_admin():
        try:
            subprocess.run([str(setupc)] + args, check=True, timeout=30)
        except subprocess.CalledProcessError as exc:
            raise RuntimeError(f'setupc 执行失败：{exc}') from exc
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError('setupc 执行超时') from exc
        return
    params = ' '.join(args)
    rc = ctypes.windll.shell32.ShellExecuteW(None, 'runas', str(setupc), params, None, 1)
    if rc <= 32:
        raise RuntimeError('请求管理员权限失败，请以管理员身份运行模拟器')
    time.sleep(1.0)
