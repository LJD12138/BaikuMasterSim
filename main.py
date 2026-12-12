# -*- coding: utf-8 -*-
"""
main.py - 百酷主控仿真器入口程序
"""

import sys
import argparse
import time

def run_gui():
    import tkinter as tk
    from app.ui.gui import BaikuSimulatorGUI

    root = tk.Tk()
    app = BaikuSimulatorGUI(root)
    root.mainloop()

def run_cli(port: str, baud: int):
    import serial
    from app.simulator.device import VirtualDeviceState
    from app.simulator.engine import BaikuSimulatorEngine

    print(f"==================================================================")
    print(f"  百酷主控串口通信全链路仿真器 (CLI 终端模式)")
    print(f"  监听串口: {port} @ {baud} bps, 8N1")
    print(f"  按 Ctrl+C 退出程序")
    print(f"==================================================================")

    device = VirtualDeviceState()
    engine = BaikuSimulatorEngine(device)

    def log_cb(direction, raw_hex, cmd_name, summary):
        ts = time.strftime("%H:%M:%S")
        color_tag = "[RX]" if direction == "RX" else "  -> [TX]"
        print(f"[{ts}] {color_tag:<9} {cmd_name:<20} | {summary}")
        print(f"           HEX: {raw_hex}")

    engine.log_callback = log_cb

    try:
        ser = serial.Serial(port, baud, timeout=0.1)
    except Exception as e:
        print(f"[错误] 无法打开串口 {port}: {e}")
        sys.exit(1)

    try:
        while True:
            data = ser.read(64)
            if data:
                out_pkts = engine.process_incoming_bytes(data)
                for pkt in out_pkts:
                    ser.write(pkt)
            else:
                device.tick()
                time.sleep(0.01)
    except KeyboardInterrupt:
        print("\n[INFO] 收到退出信号，关闭串口...")
    finally:
        ser.close()

def main():
    parser = argparse.ArgumentParser(description="百酷主控串口通信仿真测试系统")
    parser.add_argument("--cli", action="store_true", help="以命令行模式启动")
    parser.add_argument("--port", type=str, default="COM1", help="串口号 (CLI 模式)")
    parser.add_argument("--baud", type=int, default=115200, help="波特率 (CLI 模式)")
    parser.add_argument("--test", action="store_true", help="运行离线全链路自测试")

    args = parser.parse_args()

    if args.test:
        import unittest
        from tests.test_full_link import TestBaikuFullLink
        suite = unittest.TestLoader().loadTestsFromTestCase(TestBaikuFullLink)
        runner = unittest.TextTestRunner(verbosity=2)
        res = runner.run(suite)
        sys.exit(0 if res.wasSuccessful() else 1)
    elif args.cli:
        run_cli(args.port, args.baud)
    else:
        run_gui()

if __name__ == "__main__":
    main()
