# -*- coding: utf-8 -*-
"""
main.py - 百酷设备协议模拟器入口

  python main.py                                   # GUI 控制台
  python main.py --cli --port COM3 --device host --version v2
  python main.py --test                            # 全量自动化测试
  python main.py --profiles                        # 列出已实现 Profile
  python main.py --mcp                             # MCP stdio 服务（供 AI 工具调用）
"""

import argparse
import sys
import time

from app.simulator.profile import (
    DEVICE_BMS, DEVICE_HOST, DEVICE_MPPT, LINK_EXTERNAL, LINK_INTERNAL,
    ROLE_MASTER, ROLE_SLAVE, DeviceProfile, preset_profiles,
)


def build_profile_from_args(args) -> DeviceProfile:
    return DeviceProfile(
        device=args.device, version=args.version, role=args.role, link=args.link,
        ota_ver=args.ota_ver, emulate_quirks=args.quirks,
        mppt_accept_0x30=args.mppt_accept_0x30,
        mppt_plot_enabled=not args.no_mppt_plot,
    )


def run_gui(lab_mode: bool = False):
    try:
        import tkinter as tk
    except ImportError:
        print('[错误] 当前 Python 未安装 tkinter，请改用 --cli 模式或安装带 tkinter 的 Python')
        sys.exit(2)
    from app.ui.gui import BaikuSimulatorGUI

    root = tk.Tk()
    BaikuSimulatorGUI(root, lab_mode=lab_mode)
    root.mainloop()


def run_host_gui(target: str):
    try:
        import tkinter  # noqa: F401
    except ImportError:
        print('[错误] 当前 Python 未安装 tkinter，请改用 --host-cli')
        sys.exit(2)
    from app.transport import parse_endpoint
    from app.ui.host_ui import HostTesterWindow

    host, port = parse_endpoint(target)
    HostTesterWindow(host, port).run()


def run_host_cli(profile: DeviceProfile, target: str) -> int:
    from app.host_client import HostClient
    from app.transport import build_demo_commands, parse_endpoint

    host, port = parse_endpoint(target)
    try:
        client = HostClient(host, port)
    except OSError as exc:
        print(f'[错误] 无法连接 {host}:{port}: {exc}')
        return 1

    print('=' * 74)
    print('  百酷上位机测试器（CLI 模式）')
    print(f'  目标 {host}:{port} | {profile.describe()}')
    print('=' * 74)
    try:
        for label, cmd, payload in build_demo_commands(profile):
            client.send(cmd, payload, profile=profile)
            print(f'TX {label:<12} 0x{cmd:02X} {payload.hex(" ").upper()}')
            expected = -1 if cmd in (0x00, 0xC7, 0xC8) else cmd + 1
            reply = None if expected == -1 else client.wait_for(expected, timeout=1.0)
            if reply is None:
                print('RX 无应答')
            else:
                print(f'RX 0x{reply.cmd:02X} {reply.payload.hex(" ").upper()} '
                      f'({len(reply.payload)}B)')
            for extra in client.drain():
                print(f'RX+ 0x{extra.cmd:02X} {extra.payload.hex(" ").upper()}')
    except OSError as exc:
        print(f'[错误] 通信中断：{exc}')
        return 1
    finally:
        client.close()
    return 0


def run_cli(profile: DeviceProfile, args):
    from app.simulator.device import VirtualDeviceState
    from app.simulator.engine import BaikuSimulatorEngine
    from app.transport import DemoTransport, SerialTransport, TcpTransport, parse_endpoint

    engine = BaikuSimulatorEngine(profile, VirtualDeviceState())
    if not engine.supported:
        print(f'[错误] {profile.describe()} 尚未实现，请使用 --profiles 查看可用组合')
        sys.exit(2)

    def log_cb(direction, raw_hex, cmd_name, summary):
        ts = time.strftime('%H:%M:%S')
        print(f'[{ts}] {direction:<5} {cmd_name:<22} | {summary}')
        print(f'        {raw_hex}')

    engine.log_callback = log_cb

    def event(msg):
        print(f'[SYS ] {msg}')

    try:
        if args.transport == 'tcp':
            host, port = parse_endpoint(args.tcp_bind)
            transport = TcpTransport(host, port, on_event=event)
            mode_text = f'TCP 监听 {host}:{transport.port}，等待 Console 连接'
        elif args.transport == 'demo':
            transport = DemoTransport(profile, loop=False, on_event=event)
            mode_text = f'演示模式，共 {len(transport.frames)} 帧'
        elif args.transport == 'virtual':
            from app.usbip_serial import UsbipSerialTransport, is_usbip_driver_ready
            from app.virtual_serial import driver_running, ensure_pair
            if is_usbip_driver_ready():
                transport = UsbipSerialTransport(on_event=event)
                mode_text = f'虚拟 USB 串口 {transport.com_port}（上位机请直接打开 {transport.com_port}）'
            elif driver_running():
                pair = ensure_pair()
                transport = SerialTransport(pair.sim_port, args.baud)
                mode_text = f'虚拟串口 {pair.sim_port}（上位机请打开 {pair.host_port}）'
            else:
                raise RuntimeError(
                    '未检测到已运行的虚拟串口驱动。请先执行 python main.py --install-usbip 安装微软签名驱动'
                )
        else:
            transport = SerialTransport(args.port, args.baud)
            mode_text = f'串口 {args.port} @ {args.baud} bps 8N1'
    except (RuntimeError, OSError, ValueError) as exc:
        print(f'[错误] {exc}')
        sys.exit(1)

    print('=' * 74)
    print('  百酷设备协议模拟器（CLI 模式）')
    print(f'  {profile.describe()}')
    print(f'  {mode_text}，Ctrl+C 退出')
    print('=' * 74)

    try:
        while True:
            data = transport.read(256)
            if data:
                for pkt in engine.process_incoming_bytes(data):
                    transport.write(pkt)
            for pkt in engine.poll_async_packets():
                transport.write(pkt)
            engine.device.tick()
            if args.transport == 'demo' and transport.done:
                time.sleep(0.1)
                break
    except KeyboardInterrupt:
        print('\n[INFO] 退出')
    finally:
        transport.close()


def run_install_usbip() -> int:
    from app.usbip_serial import (
        find_bundled_usbip_installer, install_bundled_usbip, is_usbip_driver_ready,
    )
    if is_usbip_driver_ready():
        print('[INFO] usbip-win2 虚拟串口驱动已安装且正常运行')
        return 0
    installer = find_bundled_usbip_installer()
    if installer is None:
        print('[错误] tools/usbip-win2/ 下未找到 usbip-win2 安装包')
        return 1
    print(f'[INFO] 启动微软签名驱动安装程序：{installer}')
    print('[INFO] 请在 UAC 与安装向导中完成安装（期间 USB 设备会短暂重连 1~2 秒）')
    try:
        install_bundled_usbip()
    except RuntimeError as exc:
        print(f'[错误] {exc}')
        return 1
    deadline = time.time() + 180
    while time.time() < deadline and not is_usbip_driver_ready():
        time.sleep(2)
    if not is_usbip_driver_ready():
        print('[错误] 等待 usbip-win2 驱动就绪超时，请确认安装已完成')
        return 1
    print('[INFO] usbip-win2 驱动已就绪！现在可使用 --transport virtual 或界面“虚拟串口”模式')
    return 0


def run_install_com0com() -> int:
    from app.virtual_serial import (
        ensure_pair, find_bundled_installer, find_setupc, install_bundled,
    )
    if find_setupc() is not None:
        print('[INFO] com0com 已安装')
    else:
        installer = find_bundled_installer()
        if installer is None:
            print('[错误] tools/com0com/ 下未找到 com0com 安装包')
            return 1
        print(f'[INFO] 启动安装程序：{installer}')
        print('[INFO] 请在 UAC/安装向导中完成安装，脚本会等待 setupc.exe 出现')
        try:
            install_bundled()
        except RuntimeError as exc:
            print(f'[错误] {exc}')
            return 1
        deadline = time.time() + 180
        while time.time() < deadline and find_setupc() is None:
            time.sleep(2)
        if find_setupc() is None:
            print('[错误] 等待 com0com 安装超时，请确认安装已完成')
            return 1
        print('[INFO] com0com 安装完成')
    try:
        pair = ensure_pair()
    except RuntimeError as exc:
        print(f'[错误] {exc}')
        return 1
    print(f'[INFO] 虚拟串口对：模拟器 {pair.sim_port} ↔ 上位机 {pair.host_port}')
    return 0


def run_tests() -> int:
    import unittest
    suite = unittest.defaultTestLoader.discover('tests', top_level_dir='.')
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    return 0 if result.wasSuccessful() else 1


def main():
    parser = argparse.ArgumentParser(description='百酷设备协议模拟器')
    parser.add_argument('--cli', action='store_true', help='命令行模式')
    parser.add_argument('--lab', action='store_true', help='实验台：模拟器 + 内置上位机单窗口')
    parser.add_argument('--host-gui', action='store_true', help='独立启动 GUI 上位机')
    parser.add_argument('--host-cli', action='store_true', help='独立启动 CLI 上位机')
    parser.add_argument('--tcp-target', default='127.0.0.1:7000',
                        help='上位机连接目标 host:port（--host-gui / --host-cli）')
    parser.add_argument('--transport', default='serial',
                        choices=['serial', 'tcp', 'demo', 'virtual'],
                        help='传输方式：serial 串口 / tcp 内置串口桥 / demo 演示脚本 / virtual 虚拟串口')
    parser.add_argument('--port', default='COM1', help='串口号（serial 模式）')
    parser.add_argument('--baud', type=int, default=115200, help='波特率（serial 模式）')
    parser.add_argument('--tcp-bind', default='127.0.0.1:7000',
                        help='TCP 串口桥监听地址 host:port（tcp 模式）')
    parser.add_argument('--test', action='store_true', help='运行全量自动化测试')
    parser.add_argument('--mcp', action='store_true',
                        help='启动 MCP stdio 服务（Trae / Claude Desktop / Cursor 调用）')
    parser.add_argument('--install-usbip', action='store_true',
                        help='安装 tools/usbip-win2/ 下微软签名的 Win11 虚拟串口驱动')
    parser.add_argument('--install-com0com', action='store_true',
                        help='安装 tools/com0com/ 下的 com0com 并创建端口对')
    parser.add_argument('--profiles', action='store_true', help='列出可用 Profile')
    parser.add_argument('--device', default=DEVICE_HOST, choices=[DEVICE_HOST, DEVICE_BMS, DEVICE_MPPT])
    parser.add_argument('--version', default='v2', help='协议版本，如 v2 / v2.1')
    parser.add_argument('--link', default=LINK_EXTERNAL, choices=[LINK_EXTERNAL, LINK_INTERNAL])
    parser.add_argument('--role', default=ROLE_MASTER, choices=[ROLE_MASTER, ROLE_SLAVE])
    parser.add_argument('--ota-ver', default='v1.1', choices=['v1', 'v1.1'])
    parser.add_argument('--quirks', action='store_true', help='实装偏差仿真模式')
    parser.add_argument('--no-mppt-plot', action='store_true', help='关闭 MPPT 0xEE 绘图推送')
    parser.add_argument('--mppt-accept-0x30', action='store_true',
                        help='MPPT 同时接受 ADDR=0x30 请求')
    args = parser.parse_args()

    if args.test:
        sys.exit(run_tests())
    if args.mcp:
        from app.mcp_server import run_stdio
        sys.exit(run_stdio())
    if args.install_usbip:
        sys.exit(run_install_usbip())
    if args.install_com0com:
        sys.exit(run_install_com0com())
    if args.profiles:
        for desc, _ in preset_profiles():
            print(desc)
        return
    if args.lab:
        run_gui(lab_mode=True)
        return
    if args.host_gui:
        run_host_gui(args.tcp_target)
        return
    if args.host_cli:
        try:
            profile = build_profile_from_args(args)
        except ValueError as exc:
            print(f'[错误] {exc}')
            sys.exit(2)
        sys.exit(run_host_cli(profile, args.tcp_target))
    if args.cli:
        try:
            profile = build_profile_from_args(args)
        except ValueError as exc:
            print(f'[错误] {exc}')
            sys.exit(2)
        run_cli(profile, args)
    else:
        run_gui()


if __name__ == '__main__':
    main()
