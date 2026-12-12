# -*- coding: utf-8 -*-
"""
gui.py - 百酷主控仿真器图形界面 (Tkinter 现代化控制台)
"""

import sys
import time
import queue
import threading
import tkinter as tk
from tkinter import ttk, messagebox
import serial
import serial.tools.list_ports

from ..protocol.codec import BaikuFrame, BaikuStreamDecoder, ADDR_MASTER, ADDR_HOST
from ..protocol.models import (
    DEV_STATE_WORK, DEV_STATE_SHUTDOWN, DEV_STATE_FAULT,
    SW_OBJ_SYSTEM, SW_OBJ_USB, SW_OBJ_LED, SW_OBJ_DCAC_DISCHG,
    SW_OBJ_DC12V, SW_OBJ_DCAC_CHG
)
from ..simulator.device import VirtualDeviceState
from ..simulator.engine import BaikuSimulatorEngine, CMD_NAME_MAP

class BaikuSimulatorGUI:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title("百酷主控串口通信全链路仿真测试系统 V2.0 (G20 Storage Master Sim)")
        self.root.geometry("1220x760")
        self.root.minsize(1050, 680)

        # 核心仿真对象
        self.device = VirtualDeviceState()
        self.engine = BaikuSimulatorEngine(self.device)

        # 串口对象
        self.ser: Optional[serial.Serial] = None
        self.is_serial_running = False
        self.rx_thread: Optional[threading.Thread] = None

        # 消息队列 (用于跨线程安全更新 UI)
        self.msg_queue = queue.Queue()

        # 绑定引擎日志回调
        self.engine.log_callback = self._on_engine_log

        # 样式风格设置
        self._setup_style()
        # 构建界面组件
        self._build_ui()
        # 初始化数据点检视树
        self._init_data_tree()
        # 刷新串口列表
        self.refresh_ports()
        # 启动定时轮询 UI 更新
        self.root.after(100, self._process_queue)
        self.root.after(500, self._refresh_telemetry_ui)

    def _setup_style(self):
        self.style = ttk.Style()
        try:
            self.style.theme_use('clam')
        except Exception:
            pass

        # 调色盘
        self.COLOR_BG = "#F4F6F9"
        self.COLOR_PANEL = "#FFFFFF"
        self.COLOR_PRIMARY = "#1E88E5"
        self.COLOR_TEXT = "#2C3E50"
        self.COLOR_RX = "#007ACC"
        self.COLOR_TX = "#2E7D32"

        self.root.configure(bg=self.COLOR_BG)
        self.style.configure("TFrame", background=self.COLOR_BG)
        self.style.configure("Panel.TFrame", background=self.COLOR_PANEL, relief="solid", borderwidth=1)
        self.style.configure("TLabelframe", background=self.COLOR_PANEL, foreground=self.COLOR_TEXT, relief="groove")
        self.style.configure("TLabelframe.Label", background=self.COLOR_PANEL, foreground=self.COLOR_PRIMARY, font=("微软雅黑", 10, "bold"))
        self.style.configure("TLabel", background=self.COLOR_PANEL, foreground=self.COLOR_TEXT, font=("微软雅黑", 9))
        self.style.configure("Header.TLabel", font=("微软雅黑", 10, "bold"))
        self.style.configure("BigVal.TLabel", font=("Segoe UI", 13, "bold"), foreground="#1565C0")
        self.style.configure("Treeview", font=("Segoe UI", 9), rowheight=22)
        self.style.configure("Treeview.Heading", font=("微软雅黑", 9, "bold"), foreground="#1565C0")
        self.style.configure("TNotebook.Tab", font=("微软雅黑", 9, "bold"), padding=[12, 4])

    def _build_ui(self):
        # 1. 顶部串口连接栏
        top_frame = ttk.Frame(self.root, padding="10 8 10 8")
        top_frame.pack(fill=tk.X)

        ttk.Label(top_frame, text="串口号:", font=("微软雅黑", 9, "bold")).pack(side=tk.LEFT, padx=(0, 4))
        self.combo_port = ttk.Combobox(top_frame, width=14, state="readonly")
        self.combo_port.pack(side=tk.LEFT, padx=(0, 8))

        btn_refresh = ttk.Button(top_frame, text="🔄 刷新", width=6, command=self.refresh_ports)
        btn_refresh.pack(side=tk.LEFT, padx=(0, 15))

        ttk.Label(top_frame, text="波特率:", font=("微软雅黑", 9, "bold")).pack(side=tk.LEFT, padx=(0, 4))
        self.combo_baud = ttk.Combobox(top_frame, values=["9600", "19200", "38400", "57600", "115200"], width=10, state="readonly")
        self.combo_baud.set("115200")
        self.combo_baud.pack(side=tk.LEFT, padx=(0, 15))

        self.btn_connect = tk.Button(
            top_frame, text="🔌 打开串口", bg="#2E7D32", fg="white", font=("微软雅黑", 9, "bold"),
            relief="raised", padx=12, pady=2, command=self.toggle_serial
        )
        self.btn_connect.pack(side=tk.LEFT, padx=(0, 20))

        # 状态指示灯与状态文字
        self.lbl_status = ttk.Label(top_frame, text="● 未连接", foreground="#D32F2F", font=("微软雅黑", 9, "bold"))
        self.lbl_status.pack(side=tk.LEFT)

        # 2. 中间主要内容区 (PanedWindow 左右分栏)
        paned = tk.PanedWindow(self.root, orient=tk.HORIZONTAL, bg="#DCDFE6", sashwidth=4)
        paned.pack(fill=tk.BOTH, expand=True, padx=10, pady=(0, 10))

        # -------------------- 左栏: 虚拟主控设备状态 --------------------
        left_container = ttk.Frame(paned, padding=5)
        paned.add(left_container, minsize=380, width=430, stretch="never")

        # 电池与核心指标
        group_bat = ttk.LabelFrame(left_container, text="🔋 储能电池总览 (0x07 / 0x08)", padding=8)
        group_bat.pack(fill=tk.X, pady=(0, 8))

        row1 = ttk.Frame(group_bat)
        row1.pack(fill=tk.X, pady=2)
        ttk.Label(row1, text="电池SOC:").pack(side=tk.LEFT)
        self.lbl_soc = ttk.Label(row1, text="85 %", style="BigVal.TLabel")
        self.lbl_soc.pack(side=tk.LEFT, padx=(5, 20))
        ttk.Label(row1, text="总电压:").pack(side=tk.LEFT)
        self.lbl_volt = ttk.Label(row1, text="51.20 V", style="BigVal.TLabel")
        self.lbl_volt.pack(side=tk.LEFT, padx=(5, 0))

        row2 = ttk.Frame(group_bat)
        row2.pack(fill=tk.X, pady=2)
        ttk.Label(row2, text="总电流:").pack(side=tk.LEFT)
        self.lbl_curr = ttk.Label(row2, text="+15.50 A", style="BigVal.TLabel")
        self.lbl_curr.pack(side=tk.LEFT, padx=(5, 6))
        self.lbl_curr_raw = ttk.Label(row2, text="[Raw: +1550]", font=("Segoe UI", 9, "bold"), foreground="#1976D2")
        self.lbl_curr_raw.pack(side=tk.LEFT, padx=(0, 15))
        ttk.Label(row2, text="最高温:").pack(side=tk.LEFT)
        self.lbl_temp = ttk.Label(row2, text="28 ℃", style="BigVal.TLabel")
        self.lbl_temp.pack(side=tk.LEFT, padx=(5, 0))

        row3 = ttk.Frame(group_bat)
        row3.pack(fill=tk.X, pady=(2, 0))
        ttk.Label(row3, text="净功率:").pack(side=tk.LEFT)
        self.lbl_net_pwr = ttk.Label(row3, text="+900 W (总入:1588W - 总出:688W)", font=("微软雅黑", 8), foreground="#555555")
        self.lbl_net_pwr.pack(side=tk.LEFT, padx=(5, 0))

        # 典型工况快速切换
        group_presets = ttk.LabelFrame(left_container, text="🎯 典型工况快速切换 (一键模拟)", padding=6)
        group_presets.pack(fill=tk.X, pady=(0, 8))

        preset_box1 = ttk.Frame(group_presets)
        preset_box1.pack(fill=tk.X, pady=1)
        tk.Button(
            preset_box1, text="⚡ 1500W大放电\n(-29.37A / Raw:-2937)", bg="#C62828", fg="white", font=("微软雅黑", 8, "bold"),
            relief="raised", command=lambda: self._apply_scenario('discharge_1500w')
        ).pack(side=tk.LEFT, padx=(0, 4), expand=True, fill=tk.X)
        tk.Button(
            preset_box1, text="☀️ 微功率抵消\n(-0.35A / Raw:-35)", bg="#E65100", fg="white", font=("微软雅黑", 8, "bold"),
            relief="raised", command=lambda: self._apply_scenario('micro_balance')
        ).pack(side=tk.LEFT, expand=True, fill=tk.X)

        preset_box2 = ttk.Frame(group_presets)
        preset_box2.pack(fill=tk.X, pady=(3, 1))
        tk.Button(
            preset_box2, text="🔌 全功率快充\n(+31.02A / Raw:+3102)", bg="#2E7D32", fg="white", font=("微软雅黑", 8, "bold"),
            relief="raised", command=lambda: self._apply_scenario('fast_charge')
        ).pack(side=tk.LEFT, padx=(0, 4), expand=True, fill=tk.X)
        tk.Button(
            preset_box2, text="⏹️ 待机零电流\n(0.00A / Raw:0)", bg="#455A64", fg="white", font=("微软雅黑", 8, "bold"),
            relief="raised", command=lambda: self._apply_scenario('standby_zero')
        ).pack(side=tk.LEFT, expand=True, fill=tk.X)

        # 支路功率
        group_pwr = ttk.LabelFrame(left_container, text="⚡ 各支路实时功率 (W)", padding=8)
        group_pwr.pack(fill=tk.X, pady=(0, 8))

        pwr_grid = ttk.Frame(group_pwr)
        pwr_grid.pack(fill=tk.X)
        ttk.Label(pwr_grid, text="PV光伏输入:").grid(row=0, column=0, sticky="w", pady=2)
        self.lbl_pv_pwr = ttk.Label(pwr_grid, text="598 W", font=("Segoe UI", 10, "bold"), foreground="#F57C00")
        self.lbl_pv_pwr.grid(row=0, column=1, sticky="w", padx=10)

        ttk.Label(pwr_grid, text="AC交流充电:").grid(row=0, column=2, sticky="w", pady=2)
        self.lbl_ac_in = ttk.Label(pwr_grid, text="990 W", font=("Segoe UI", 10, "bold"), foreground="#388E3C")
        self.lbl_ac_in.grid(row=0, column=3, sticky="w", padx=10)

        ttk.Label(pwr_grid, text="AC逆变放电:").grid(row=1, column=0, sticky="w", pady=2)
        self.lbl_ac_out = ttk.Label(pwr_grid, text="616 W", font=("Segoe UI", 10, "bold"), foreground="#7B1FA2")
        self.lbl_ac_out.grid(row=1, column=1, sticky="w", padx=10)

        ttk.Label(pwr_grid, text="USB 模块:").grid(row=1, column=2, sticky="w", pady=2)
        self.lbl_usb_pwr = ttk.Label(pwr_grid, text="42 W", font=("Segoe UI", 10, "bold"))
        self.lbl_usb_pwr.grid(row=1, column=3, sticky="w", padx=10)

        ttk.Label(pwr_grid, text="DC 12V输出:").grid(row=2, column=0, sticky="w", pady=2)
        self.lbl_dc_pwr = ttk.Label(pwr_grid, text="30 W", font=("Segoe UI", 10, "bold"))
        self.lbl_dc_pwr.grid(row=2, column=1, sticky="w", padx=10)

        # 6路开关与状态控制
        group_sw = ttk.LabelFrame(left_container, text="🎛 6 路独立开关控制 (Page 16 / 0x01 交互)", padding=8)
        group_sw.pack(fill=tk.X, pady=(0, 8))

        sw_grid = ttk.Frame(group_sw)
        sw_grid.pack(fill=tk.X)

        self.sw_btns = {}
        sw_defs = [
            (SW_OBJ_SYSTEM, "系统总开关"),
            (SW_OBJ_USB, "USB 模块"),
            (SW_OBJ_LED, "LED 照明"),
            (SW_OBJ_DCAC_DISCHG, "DCAC 放电"),
            (SW_OBJ_DC12V, "DC 12V"),
            (SW_OBJ_DCAC_CHG, "市电充电")
        ]

        for idx, (obj_id, title) in enumerate(sw_defs):
            r = idx // 3
            c = idx % 3
            btn = tk.Button(
                sw_grid, text=f"{title}\n[开]", bg="#4CAF50", fg="white", font=("微软雅黑", 9),
                width=11, relief="raised", command=lambda o=obj_id: self._toggle_switch_manual(o)
            )
            btn.grid(row=r, column=c, padx=3, pady=3)
            self.sw_btns[obj_id] = btn

        # 故障与告警注入面板
        group_fault = ttk.LabelFrame(left_container, text="🚨 告警故障注入 (检验 Page 18 告警联动)", padding=8)
        group_fault.pack(fill=tk.X, pady=(0, 8))

        fault_grid = ttk.Frame(group_fault)
        fault_grid.pack(fill=tk.X)

        self.chk_sys_ot = tk.BooleanVar(value=False)
        self.chk_bus_ov = tk.BooleanVar(value=False)
        self.chk_dcac_err = tk.BooleanVar(value=False)
        self.chk_mppt_err = tk.BooleanVar(value=False)

        cb1 = ttk.Checkbutton(fault_grid, text="系统整机过温", variable=self.chk_sys_ot, command=self._update_fault_injection)
        cb1.grid(row=0, column=0, sticky="w", pady=2)
        cb2 = ttk.Checkbutton(fault_grid, text="母线电池过压", variable=self.chk_bus_ov, command=self._update_fault_injection)
        cb2.grid(row=0, column=1, sticky="w", pady=2)
        cb3 = ttk.Checkbutton(fault_grid, text="逆变过流短路", variable=self.chk_dcac_err, command=self._update_fault_injection)
        cb3.grid(row=1, column=0, sticky="w", pady=2)
        cb4 = ttk.Checkbutton(fault_grid, text="MPPT光伏故障", variable=self.chk_mppt_err, command=self._update_fault_injection)
        cb4.grid(row=1, column=1, sticky="w", pady=2)

        btn_box = ttk.Frame(group_fault)
        btn_box.pack(fill=tk.X, pady=(4, 0))
        tk.Button(btn_box, text="⚡ 注入复合故障", bg="#D32F2F", fg="white", font=("微软雅黑", 8, "bold"), relief="raised", command=self._inject_multi_fault).pack(side=tk.LEFT, padx=2)
        tk.Button(btn_box, text="🛡️ 一键清除恢复", bg="#2E7D32", fg="white", font=("微软雅黑", 8, "bold"), relief="raised", command=self._clear_all_faults).pack(side=tk.LEFT, padx=4)

        # OTA 固件升级与版本管理面板 (0x80~0x89, 0xC2~0xC8)
        group_ota = ttk.LabelFrame(left_container, text="📦 固件升级 (OTA) 与版本管理", padding=8)
        group_ota.pack(fill=tk.X, pady=(0, 8))

        ota_grid = ttk.Frame(group_ota)
        ota_grid.pack(fill=tk.X)

        ttk.Label(ota_grid, text="主控版本:").grid(row=0, column=0, sticky="w", pady=2)
        self.lbl_ver_main = ttk.Label(ota_grid, text=f"{self.device.main_sw_ver} / {self.device.main_hw_ver}", font=("Segoe UI", 9, "bold"))
        self.lbl_ver_main.grid(row=0, column=1, sticky="w", padx=4)

        ttk.Label(ota_grid, text="BMS 版本:").grid(row=1, column=0, sticky="w", pady=2)
        self.lbl_ver_bms = ttk.Label(ota_grid, text=f"{self.device.bms_sw_ver} / {self.device.bms_hw_ver}", font=("Segoe UI", 9, "bold"))
        self.lbl_ver_bms.grid(row=1, column=1, sticky="w", padx=4)

        ttk.Label(ota_grid, text="OTA 状态:").grid(row=2, column=0, sticky="w", pady=2)
        self.lbl_ota_status = ttk.Label(ota_grid, text="待命中 (就绪)", foreground="#757575", font=("微软雅黑", 9, "bold"))
        self.lbl_ota_status.grid(row=2, column=1, sticky="w", padx=4)

        self.progress_ota = ttk.Progressbar(group_ota, orient="horizontal", mode="determinate")
        self.progress_ota.pack(fill=tk.X, pady=(4, 0))

        # -------------------- 右栏: Notebook 双模式 (通信报文监视 + 全量数据点检视) --------------------
        right_container = ttk.Frame(paned, padding=5)
        paned.add(right_container, minsize=520, stretch="always")

        self.right_notebook = ttk.Notebook(right_container)
        self.right_notebook.pack(fill=tk.BOTH, expand=True)

        # Tab 1: 📡 串口全链路实时通信报文监视
        tab_log = ttk.Frame(self.right_notebook, padding=6)
        self.right_notebook.add(tab_log, text=" 📡 串口通信报文监视 (交互流) ")

        tool_bar = ttk.Frame(tab_log)
        tool_bar.pack(fill=tk.X, pady=(0, 6))

        self.var_autoscroll = tk.BooleanVar(value=True)
        ttk.Checkbutton(tool_bar, text="自动滚动", variable=self.var_autoscroll).pack(side=tk.LEFT)
        btn_clear = ttk.Button(tool_bar, text="🗑 清空日志", command=self._clear_log)
        btn_clear.pack(side=tk.RIGHT)

        # 报文文本框
        text_frame = ttk.Frame(tab_log)
        text_frame.pack(fill=tk.BOTH, expand=True)

        self.txt_log = tk.Text(text_frame, wrap=tk.NONE, font=("Consolas", 9), bg="#1E1E1E", fg="#D4D4D4")
        scroll_y = ttk.Scrollbar(text_frame, orient=tk.VERTICAL, command=self.txt_log.yview)
        scroll_x = ttk.Scrollbar(text_frame, orient=tk.HORIZONTAL, command=self.txt_log.xview)
        self.txt_log.configure(yscrollcommand=scroll_y.set, xscrollcommand=scroll_x.set)

        scroll_y.pack(side=tk.RIGHT, fill=tk.Y)
        scroll_x.pack(side=tk.BOTTOM, fill=tk.X)
        self.txt_log.pack(fill=tk.BOTH, expand=True)

        # 标签颜色配置
        self.txt_log.tag_config("TIME", foreground="#808080")
        self.txt_log.tag_config("RX", foreground="#4FC3F7", font=("Consolas", 9, "bold"))
        self.txt_log.tag_config("TX", foreground="#81C784", font=("Consolas", 9, "bold"))
        self.txt_log.tag_config("CMD", foreground="#FFB74D", font=("Consolas", 9, "bold"))
        self.txt_log.tag_config("RAW", foreground="#9E9E9E")
        self.txt_log.tag_config("INFO", foreground="#CE93D8")

        # Tab 2: 📊 实时数据点对齐检视表 (对齐迪文屏所有页面具体数值)
        tab_inspect = ttk.Frame(self.right_notebook, padding=6)
        self.right_notebook.add(tab_inspect, text=" 📊 实时数据点对齐检视表 (对齐屏幕所有Page数据) ")

        tree_bar = ttk.Frame(tab_inspect)
        tree_bar.pack(fill=tk.X, pady=(0, 6))

        ttk.Label(tree_bar, text="💡 提示: 下表列出仿真器当前下发给迪文屏的各页面全部物理数据点，可直接与屏幕显示数值对比", foreground="#1565C0", font=("微软雅黑", 9)).pack(side=tk.LEFT)
        ttk.Button(tree_bar, text="🔽 展开全部", command=self._expand_all_tree).pack(side=tk.RIGHT, padx=4)
        ttk.Button(tree_bar, text="🔼 折叠全部", command=self._collapse_all_tree).pack(side=tk.RIGHT)

        tree_frame = ttk.Frame(tab_inspect)
        tree_frame.pack(fill=tk.BOTH, expand=True)

        self.tree_inspect = ttk.Treeview(tree_frame, selectmode="browse")
        t_scroll_y = ttk.Scrollbar(tree_frame, orient=tk.VERTICAL, command=self.tree_inspect.yview)
        t_scroll_x = ttk.Scrollbar(tree_frame, orient=tk.HORIZONTAL, command=self.tree_inspect.xview)
        self.tree_inspect.configure(yscrollcommand=t_scroll_y.set, xscrollcommand=t_scroll_x.set)

        t_scroll_y.pack(side=tk.RIGHT, fill=tk.Y)
        t_scroll_x.pack(side=tk.BOTTOM, fill=tk.X)
        self.tree_inspect.pack(fill=tk.BOTH, expand=True)

        # 底部状态栏
        bottom_bar = ttk.Frame(self.root, padding="10 4 10 4")
        bottom_bar.pack(fill=tk.X)
        self.lbl_stats = ttk.Label(
            bottom_bar,
            text="接收统计: 0x07概览: 0 次 | 0x09电池: 0 次 | 0x0B逆变: 0 次 | 0x01开关: 0 次 | 0x40功率: 0 次 | 0x80版本: 0 次",
            font=("微软雅黑", 8), foreground="#606266"
        )
        self.lbl_stats.pack(side=tk.LEFT)

    def refresh_ports(self):
        """枚举可用串口"""
        ports = serial.tools.list_ports.comports()
        port_list = [p.device for p in ports]
        self.combo_port['values'] = port_list
        if port_list:
            if not self.combo_port.get() or self.combo_port.get() not in port_list:
                self.combo_port.set(port_list[0])
        else:
            self.combo_port.set("无可用串口")

    def toggle_serial(self):
        if not self.is_serial_running:
            port_name = self.combo_port.get()
            if not port_name or "无" in port_name:
                messagebox.showerror("错误", "请先选择一个有效的串口！")
                return

            try:
                baud = int(self.combo_baud.get())
                self.ser = serial.Serial(port_name, baud, timeout=0.1)
                self.is_serial_running = True
                self.btn_connect.config(text="⏹ 关闭串口", bg="#C62828")
                self.lbl_status.config(text=f"● 运行中 ({port_name} @ {baud})", foreground="#2E7D32")
                self.combo_port.config(state="disabled")
                self.combo_baud.config(state="disabled")

                # 启动串口接收后台线程
                self.rx_thread = threading.Thread(target=self._serial_worker, daemon=True)
                self.rx_thread.start()
            except Exception as e:
                messagebox.showerror("串口打开失败", str(e))
        else:
            self.is_serial_running = False
            if self.ser:
                try:
                    self.ser.close()
                except Exception:
                    pass
            self.ser = None
            self.btn_connect.config(text="🔌 打开串口", bg="#2E7D32")
            self.lbl_status.config(text="● 未连接", foreground="#D32F2F")
            self.combo_port.config(state="readonly")
            self.combo_baud.config(state="readonly")

    def _serial_worker(self):
        """串口读写线程"""
        while self.is_serial_running and self.ser and self.ser.is_open:
            try:
                data = self.ser.read(64)
                if data:
                    # 隔离数据处理异常与串口底层 I/O 异常，防止协议处理异常杀掉读写循环
                    try:
                        out_packets = self.engine.process_incoming_bytes(data)
                        for pkt in out_packets:
                            self.ser.write(pkt)
                    except Exception as pe:
                        self.msg_queue.put(("LOG", ("SYS", data.hex(' ').upper(), "数据处理异常", str(pe))))
                else:
                    time.sleep(0.01)
            except Exception as e:
                if self.is_serial_running:
                    self.msg_queue.put(("LOG", ("SYS", "", "串口异常", str(e))))
                    self.msg_queue.put(("SERIAL_DISCONNECT", None))
                break

    def _on_engine_log(self, direction: str, raw_hex: str, cmd_name: str, summary: str):
        self.msg_queue.put(("LOG", (direction, raw_hex, cmd_name, summary)))

    def _process_queue(self):
        """主线程定时消费日志队列"""
        while not self.msg_queue.empty():
            msg_type, data = self.msg_queue.get_nowait()
            if msg_type == "LOG":
                direction, raw_hex, cmd_name, summary = data
                timestamp = time.strftime("%H:%M:%S")

                self.txt_log.insert(tk.END, f"[{timestamp}] ", "TIME")
                self.txt_log.insert(tk.END, f"{direction:<3} ", direction)
                self.txt_log.insert(tk.END, f"{cmd_name:<20} ", "CMD")
                self.txt_log.insert(tk.END, f"| {summary}\n", "INFO")
                self.txt_log.insert(tk.END, f"      HEX: {raw_hex}\n", "RAW")

                if self.var_autoscroll.get():
                    self.txt_log.see(tk.END)
            elif msg_type == "SERIAL_DISCONNECT":
                if self.is_serial_running:
                    self.toggle_serial()

        self.root.after(100, self._process_queue)

    def _refresh_telemetry_ui(self):
        """定时刷新左侧状态面板"""
        self.device.tick()

        # 刷新电池
        self.lbl_soc.config(text=f"{self.device.soc} %")
        self.lbl_volt.config(text=f"{self.device.bat_volt / 100:.2f} V")
        sign = "+" if self.device.bat_curr >= 0 else ""
        self.lbl_curr.config(text=f"{sign}{self.device.bat_curr / 100:.2f} A")
        self.lbl_curr_raw.config(text=f"[Raw: {self.device.bat_curr:+d}]")
        self.lbl_temp.config(text=f"{self.device.bat_temp_max} ℃")

        # 刷新功率与净功率
        pin, pout, net_p = self.device.get_net_power()
        net_sign = "+" if net_p >= 0 else ""
        self.lbl_net_pwr.config(text=f"{net_sign}{net_p} W (总入:{pin}W - 总出:{pout}W)")
        self.lbl_pv_pwr.config(text=f"{int(self.device.pv_pwr / 10)} W")
        self.lbl_ac_in.config(text=f"{self.device.ac_in_pwr} W")
        self.lbl_ac_out.config(text=f"{self.device.ac_out_pwr} W")
        self.lbl_usb_pwr.config(text=f"{self.device.usb_total_pwr} W")
        self.lbl_dc_pwr.config(text=f"{self.device.dc_total_pwr} W")

        # 刷新开关按钮外观
        states = {
            SW_OBJ_SYSTEM: self.device.sys_state == DEV_STATE_WORK,
            SW_OBJ_USB: self.device.usb_state == DEV_STATE_WORK,
            SW_OBJ_LED: self.device.led_state == DEV_STATE_WORK,
            SW_OBJ_DCAC_DISCHG: self.device.dcac_dischg_state == DEV_STATE_WORK,
            SW_OBJ_DC12V: self.device.dc_state == DEV_STATE_WORK,
            SW_OBJ_DCAC_CHG: self.device.dcac_chg_state == DEV_STATE_WORK,
        }
        titles = {
            SW_OBJ_SYSTEM: "系统总开关",
            SW_OBJ_USB: "USB 模块",
            SW_OBJ_LED: "LED 照明",
            SW_OBJ_DCAC_DISCHG: "DCAC 放电",
            SW_OBJ_DC12V: "DC 12V",
            SW_OBJ_DCAC_CHG: "市电充电"
        }
        for obj_id, is_on in states.items():
            btn = self.sw_btns.get(obj_id)
            if btn:
                if is_on:
                    btn.config(text=f"{titles[obj_id]}\n[开启]", bg="#2E7D32")
                else:
                    btn.config(text=f"{titles[obj_id]}\n[关闭]", bg="#757575")

        # 刷新 OTA 状态
        if self.device.ota_active:
            tot = self.device.ota_total_packs or 1
            cur = self.device.ota_received_packs
            pct = int((cur / tot) * 100)
            self.progress_ota["value"] = pct
            self.lbl_ota_status.config(text=f"传输中: {cur}/{tot} ({pct}%)", foreground="#E65100")
        else:
            self.progress_ota["value"] = 0
            self.lbl_ota_status.config(text="待命中 (就绪)", foreground="#757575")

        # 刷新全量数据点检视表
        self._update_data_tree()

        # 刷新统计信息
        st = self.engine.cmd_stats
        c7 = st.get(0x07, 0)
        c9 = st.get(0x09, 0)
        cb = st.get(0x0B, 0)
        c1 = st.get(0x01, 0)
        c40 = st.get(0x40, 0)
        c80 = st.get(0x80, 0)
        c82 = st.get(0x82, 0)
        c84 = st.get(0x84, 0)
        c88 = st.get(0x88, 0)
        cc5 = st.get(0xC5, 0)
        self.lbl_stats.config(text=f"统计: 0x07概览:{c7} | 0x09BMS:{c9} | 0x0B逆变:{cb} | 0x01开关:{c1} | 0x40功率:{c40} | 0x80版本:{c80} | 0x82写参:{c82} | 0x84日志:{c84} | 0x88OTA:{c88} | 0xC5包:{cc5}")

        self.root.after(500, self._refresh_telemetry_ui)

    def _toggle_switch_manual(self, obj: int):
        """手动点击界面开关按钮切换状态"""
        self.device.handle_switch_command(obj, 0xFF)  # 翻转
        self._refresh_telemetry_ui()

    def _apply_scenario(self, name: str):
        """快速切换预设典型测试工况"""
        self.device.apply_preset_scenario(name)
        self._refresh_telemetry_ui()

    def _update_fault_injection(self):
        """更新故障注入标志"""
        self.device.inject_fault('sys_ot', enable=self.chk_sys_ot.get())
        self.device.inject_fault('bus_ov', enable=self.chk_bus_ov.get())
        self.device.inject_fault('dcac_fault', enable=self.chk_dcac_err.get())
        self.device.inject_fault('mppt_fault', enable=self.chk_mppt_err.get())

    def _inject_multi_fault(self):
        """注入复合故障"""
        self.chk_sys_ot.set(True)
        self.chk_bus_ov.set(True)
        self.chk_dcac_err.set(True)
        self.chk_mppt_err.set(True)
        self._update_fault_injection()

    def _clear_all_faults(self):
        """一键清除恢复正常"""
        self.chk_sys_ot.set(False)
        self.chk_bus_ov.set(False)
        self.chk_dcac_err.set(False)
        self.chk_mppt_err.set(False)
        self.device.inject_fault('clear_all')

    def _clear_log(self):
        self.txt_log.delete("1.0", tk.END)

    def _expand_all_tree(self):
        for item in self.tree_inspect.get_children():
            self.tree_inspect.item(item, open=True)

    def _collapse_all_tree(self):
        for item in self.tree_inspect.get_children():
            self.tree_inspect.item(item, open=False)

    def _init_data_tree(self):
        """初始化全局数据点检视树控件"""
        self.tree_inspect["columns"] = ("val", "unit", "reg", "raw")
        self.tree_inspect.column("#0", width=250, minwidth=180)
        self.tree_inspect.column("val", width=160, minwidth=110, anchor="center")
        self.tree_inspect.column("unit", width=140, minwidth=100, anchor="center")
        self.tree_inspect.column("reg", width=160, minwidth=110, anchor="center")
        self.tree_inspect.column("raw", width=110, minwidth=70, anchor="center")

        self.tree_inspect.heading("#0", text=" 模块与协议数据点名称", anchor="w")
        self.tree_inspect.heading("val", text="当前实时物理数值", anchor="center")
        self.tree_inspect.heading("unit", text="物理单位 / 说明", anchor="center")
        self.tree_inspect.heading("reg", text="协议字段 / 类型", anchor="center")
        self.tree_inspect.heading("raw", text="十六进制 (Raw)", anchor="center")

        categories = [
            ("cat_p1", "📑 Page 1: 主页能量概览 (0x07 / 0x08)", [
                ("p1_sys_st", "系统主工作状态", "DevState_E (6=工作中)", "0x08 Offset 0 [B]"),
                ("p1_volt", "电池总电压", "0.01 V", "0x08 Offset 1~2 [H]"),
                ("p1_curr", "电池总电流", "0.01 A (正充负放)", "0x08 Offset 3~4 [h]"),
                ("p1_soc", "电池荷电状态 (SOC)", "1 %", "0x08 Offset 13 [B]"),
                ("p1_chg_perm", "允许充电标志", "布尔 (1=允许/0=禁)", "0x08 Offset 5 [B]"),
                ("p1_dsg_perm", "允许放电标志", "布尔 (1=允许/0=禁)", "0x08 Offset 6 [B]"),
                ("p1_pin", "整机总输入功率", "1 W (光伏+市电)", "主机计算推算"),
                ("p1_pout", "整机总输出功率", "1 W (交流+USB+DC)", "主机计算推算"),
                ("p1_flow", "能量流动方向", "0:待机 1:充 2:放", "主页动态流向箭头"),
                ("p1_mod_usb", "USB 模块工作状态", "DevState_E", "0x08 Offset 7 [B]"),
                ("p1_mod_dcac_d", "DCAC 逆变放电状态", "DevState_E", "0x08 Offset 9 [B]"),
                ("p1_mod_dc", "DC 12V 运行状态", "DevState_E", "0x08 Offset 10 [B]"),
                ("p1_mod_dcac_c", "DCAC 交流充电状态", "DevState_E", "0x08 Offset 11 [B]"),
                ("p1_mod_mppt", "MPPT 光伏充电状态", "DevState_E", "0x08 Offset 12 [B]"),
            ]),
            ("cat_p10", "🔋 Page 10: BMS 电池遥测 (0x09 / 0x0A)", [
                ("bms_soc", "电池总 SOC", "1 %", "0x0A Offset 19~20 [H]"),
                ("bms_curr", "电池总电流", "0.01 A", "0x0A Offset 21~22 [h]"),
                ("bms_chg_full", "预估充满剩余时间", "1 分钟", "0x0A Offset 23~24 [H]"),
                ("bms_dsg_empty", "预估放空剩余时间", "1 分钟", "0x0A Offset 25~26 [H]"),
                ("bms_max_chg_p", "许可最大充电功率", "1 W", "0x0A Offset 27~28 [H]"),
                ("bms_max_dsg_p", "许可最大放电功率", "1 W", "0x0A Offset 29~30 [H]"),
                ("bms_single_soc", "主机单机 SOC", "1 %", "0x0A Offset 35~36 [H]"),
                ("bms_single_v", "主机单机总电压", "0.01 V", "0x0A Offset 37~38 [H]"),
                ("bms_single_i", "主机单机电流", "0.01 A", "0x0A Offset 39~40 [h]"),
                ("bms_cap", "主机估算容量", "0.1 Ah (1000=100Ah)", "0x0A Offset 41~42 [H]"),
                ("bms_cycle", "充放电循环次数", "1 次", "0x0A Offset 43~44 [H]"),
                ("bms_tmax", "电池最高温度", "1 ℃", "0x0A Offset 45~46 [h]"),
                ("bms_tmin", "电池最低温度", "1 ℃", "0x0A Offset 47~48 [h]"),
                ("bms_board_t", "主控板载温度", "1 ℃", "0x0A Offset 49~50 [h]"),
                ("bms_err", "BMS 综合错误状态码", "32位位图", "0x0A Offset 51~54 [I]"),
            ]),
            ("cat_p11", "⚡ Page 11: DCAC 逆变详细参数 (0x0B / 0x0C)", [
                ("dcac_in_v", "交流输入电压", "0.1 V", "0x0C Offset 15~16 [H]"),
                ("dcac_in_i", "交流输入电流", "0.1 A", "0x0C Offset 17~18 [H]"),
                ("dcac_in_p", "交流输入功率", "1 W", "0x0C Offset 19~20 [H]"),
                ("dcac_in_f", "交流输入频率", "0.1 Hz", "0x0C Offset 23~24 [H]"),
                ("dcac_out_v", "逆变输出电压", "0.1 V", "0x0C Offset 25~26 [H]"),
                ("dcac_out_i", "逆变输出电流", "0.1 A", "0x0C Offset 27~28 [H]"),
                ("dcac_out_p", "逆变输出功率", "1 W", "0x0C Offset 29~30 [H]"),
                ("dcac_out_f", "逆变输出频率", "0.1 Hz", "0x0C Offset 31~32 [H]"),
                ("dcac_chg_p", "当前实际充电功率", "1 W", "0x0C Offset 39~40 [h]"),
                ("dcac_max_in_p", "最大允许输入功率", "1 W", "0x0C Offset 41~42 [H]"),
                ("dcac_tmax", "逆变最高温度", "1 ℃", "0x0C Offset 43~44 [h]"),
                ("dcac_ustate", "逆变工作状态字", "16位位图 (0x0100放)", "0x0C Offset 47~48 [H]"),
            ]),
            ("cat_p12", "☀️ Page 12: MPPT 光伏充电详细参数 (0x0D / 0x0E)", [
                ("mppt_in_v", "光伏 PV 输入电压", "0.1 V", "0x0E Offset 18~19 [H]"),
                ("mppt_in_i", "光伏 PV 输入电流", "0.01 A", "0x0E Offset 20~21 [H]"),
                ("mppt_in_p", "光伏 PV 输入功率", "0.1 W", "0x0E Offset 22~23 [H]"),
                ("mppt_out_v", "电池充电端电压", "0.1 V", "0x0E Offset 24~25 [H]"),
                ("mppt_out_i", "电池充电端电流", "0.01 A", "0x0E Offset 26~27 [H]"),
                ("mppt_out_p", "电池充电端功率", "0.1 W", "0x0E Offset 28~29 [H]"),
                ("mppt_set_p", "MPPT 设定充电功率", "1 W", "0x0E Offset 10~11 [H]"),
                ("mppt_mode", "工作模式", "1:PV太阳能 2:适配器", "0x0E Offset 1 [B]"),
                ("mppt_tmax", "MPPT 模块最高温度", "1 ℃", "0x0E Offset 13~14 [h]"),
            ]),
            ("cat_p13", "🔌 Page 13: USB 模块详细参数 (0x0F / 0x10)", [
                ("usb_out_p", "USB 输出总功率", "1 W", "0x10 Offset 10~11 [H]"),
                ("usb_pd_p", "Type-C / PD 输出功率", "1 W", "0x10 Offset 14~15 [H]"),
                ("usb_wc_p", "无线充电板输出功率", "1 W", "0x10 Offset 12~13 [H]"),
                ("usb_in_v", "USB 母线输入电压", "0.1 V", "0x10 Offset 6~7 [H]"),
                ("usb_in_i", "USB 母线输入电流", "0.1 A", "0x10 Offset 8~9 [H]"),
                ("usb_tmax", "USB 模块最高温度", "1 ℃", "0x10 Offset 16~17 [h]"),
            ]),
            ("cat_p14", "🚗 Page 14: DC 12V 详细参数 (0x11 / 0x12)", [
                ("dc_out_v", "DC 12V 输出电压", "0.1 V", "0x12 Offset 6~7 [H]"),
                ("dc_out_i", "DC 12V 输出电流", "0.1 A", "0x12 Offset 8~9 [H]"),
                ("dc_pwr", "DC 12V 输出总功率", "1 W", "0x12 Offset 10~11 [H]"),
                ("dc_in_v", "DC 母线输入电压", "0.1 V", "0x12 Offset 2~3 [H]"),
                ("dc_in_i", "DC 母线输入电流", "0.1 A", "0x12 Offset 4~5 [H]"),
                ("dc_tmax", "DC 12V 模块最高温度", "1 ℃", "0x12 Offset 16~17 [h]"),
            ]),
            ("cat_p15", "🖥️ Page 15: System 全局系统参数 (0x13 / 0x14)", [
                ("sys_pin", "整机输入总功率", "1 W", "0x14 Offset 29~30 [H]"),
                ("sys_pout", "整机输出总功率", "1 W", "0x14 Offset 27~28 [H]"),
                ("sys_vmax", "母线/单体最高电压", "0.1 V", "0x14 Offset 23~24 [H]"),
                ("sys_vmin", "母线/单体最低电压", "0.1 V", "0x14 Offset 25~26 [H]"),
                ("sys_tmax", "整机最高环境温度", "1 ℃", "0x14 Offset 17~18 [h]"),
                ("sys_tmin", "整机最低环境温度", "1 ℃", "0x14 Offset 19~20 [h]"),
                ("sys_board_t", "主控板载最高温度", "1 ℃", "0x14 Offset 21~22 [h]"),
                ("sys_mppt_set", "MPPT 设定充电功率", "1 W", "0x14 Offset 7~8 [H]"),
                ("sys_dcac_set", "DCAC 设定充电功率", "1 W", "0x14 Offset 9~10 [H]"),
            ]),
            ("cat_p17", "⚙️ Page 17: 版本、校准与记忆设置 (0x80/0x40/0x44)", [
                ("ver_main_sw", "主控软件版本号", "ASCII 字符串", "0x80 MO=1 (主控)"),
                ("ver_main_hw", "主控硬件版本号", "ASCII 字符串", "0x80 MO=1 (主控)"),
                ("ver_bms_sw", "BMS 软件版本号", "ASCII 字符串", "0x80 MO=2 (BMS)"),
                ("ver_bms_hw", "BMS 硬件版本号", "ASCII 字符串", "0x80 MO=2 (BMS)"),
                ("set_cali_adc", "电流零点校准基准 ADC", "ADC 计数值", "CMD 0x44 -> 0x45"),
                ("set_print_mask", "Print 调试打印掩码", "32位位图 (0x84/0x86)", "0x84~0x87"),
            ]),
            ("cat_p18", "🚨 Page 18: 告警中心与错误状态字 (Alarms)", [
                ("err_sys", "系统主错误状态字", "位图 (bit0过温 bit2过压...)", "0x14 Offset 1~2 [H]"),
                ("err_bms", "BMS 电池错误状态码", "64位位图", "0x0A Offset 1~8 [Q]"),
                ("err_dcac", "DCAC 逆变错误状态码", "32位位图", "0x0C Offset 1~4 [I]"),
                ("err_mppt", "MPPT 光伏错误状态码", "32位位图", "0x0E Offset 2~5 [I]"),
                ("err_usb", "USB 错误位图", "8位位图", "0x10 Offset 1 [B]"),
                ("err_dc", "DC 12V 错误位图", "8位位图", "0x12 Offset 1 [B]"),
                ("err_cnt", "当前活动告警总数", "项", "统计计数"),
            ])
        ]

        for cat_id, cat_title, items in categories:
            self.tree_inspect.insert("", "end", cat_id, text=cat_title, open=True)
            for item_id, item_title, default_unit, reg_info in items:
                self.tree_inspect.insert(cat_id, "end", item_id, text=f"  {item_title}", values=("-", default_unit, reg_info, "-"))

    def _update_data_tree(self):
        """刷新检视树中所有数据点的实时物理值"""
        d = self.device
        tot_pin = int(d.pv_pwr / 10) + d.ac_in_pwr
        tot_pout = d.ac_out_pwr + d.usb_total_pwr + d.dc_total_pwr
        flow_dir = d.get_flow_direction()
        flow_str = "0 (待机)" if flow_dir == 0 else ("1 (充电中)" if flow_dir == 1 else "2 (放电中)")

        updates = {
            # Page 1
            "p1_sys_st": (f"{d.sys_state} (DEV_STATE_WORK)" if d.sys_state == 6 else f"{d.sys_state}", f"0x{d.sys_state:02X}"),
            "p1_volt": (f"{d.bat_volt/100:.2f} V", f"0x{d.bat_volt:04X} ({d.bat_volt})"),
            "p1_curr": (f"{d.bat_curr/100:+.2f} A", f"0x{(d.bat_curr & 0xFFFF):04X} ({d.bat_curr:+d})"),
            "p1_soc": (f"{d.soc} %", f"0x{d.soc:02X}"),
            "p1_chg_perm": ("1 (允许充电)" if d.chg_perm else "0 (禁止充电)", f"0x{d.chg_perm:02X}"),
            "p1_dsg_perm": ("1 (允许放电)" if d.dsg_perm else "0 (禁止放电)", f"0x{d.dsg_perm:02X}"),
            "p1_pin": (f"{tot_pin} W", f"0x{tot_pin:04X} ({tot_pin})"),
            "p1_pout": (f"{tot_pout} W", f"0x{tot_pout:04X} ({tot_pout})"),
            "p1_flow": (flow_str, f"0x{flow_dir:02X}"),
            "p1_mod_usb": (f"{d.usb_state} (工作)" if d.usb_state == 6 else f"{d.usb_state}", f"0x{d.usb_state:02X}"),
            "p1_mod_dcac_d": (f"{d.dcac_dischg_state} (工作)" if d.dcac_dischg_state == 6 else f"{d.dcac_dischg_state}", f"0x{d.dcac_dischg_state:02X}"),
            "p1_mod_dc": (f"{d.dc_state} (工作)" if d.dc_state == 6 else f"{d.dc_state}", f"0x{d.dc_state:02X}"),
            "p1_mod_dcac_c": (f"{d.dcac_chg_state} (工作)" if d.dcac_chg_state == 6 else f"{d.dcac_chg_state}", f"0x{d.dcac_chg_state:02X}"),
            "p1_mod_mppt": (f"{d.mppt_state} (工作)" if d.mppt_state == 6 else f"{d.mppt_state}", f"0x{d.mppt_state:02X}"),

            # Page 10
            "bms_soc": (f"{d.soc} %", f"0x{d.soc:04X}"),
            "bms_curr": (f"{d.bat_curr/100:+.2f} A", f"0x{(d.bat_curr & 0xFFFF):04X} ({d.bat_curr:+d})"),
            "bms_chg_full": (f"{d.chg_full_min} 分钟", f"0x{d.chg_full_min:04X}"),
            "bms_dsg_empty": (f"{d.dsg_empty_min} 分钟", f"0x{d.dsg_empty_min:04X}"),
            "bms_max_chg_p": ("1000 W", "0x03E8"),
            "bms_max_dsg_p": ("2000 W", "0x07D0"),
            "bms_single_soc": (f"{d.soc} %", f"0x{d.soc:04X}"),
            "bms_single_v": (f"{d.bat_volt/100:.2f} V", f"0x{d.bat_volt:04X} ({d.bat_volt})"),
            "bms_single_i": (f"{d.bat_curr/100:+.2f} A", f"0x{(d.bat_curr & 0xFFFF):04X} ({d.bat_curr:+d})"),
            "bms_cap": ("100.0 Ah", "0x03E8"),
            "bms_cycle": (f"{d.cycle_cnt} 次", f"0x{d.cycle_cnt:04X}"),
            "bms_tmax": (f"{d.bat_temp_max} ℃", f"0x{(d.bat_temp_max & 0xFFFF):04X}"),
            "bms_tmin": (f"{d.bat_temp_min} ℃", f"0x{(d.bat_temp_min & 0xFFFF):04X}"),
            "bms_board_t": (f"{d.sys_temp_board} ℃", f"0x{(d.sys_temp_board & 0xFFFF):04X}"),
            "bms_err": (f"0x{d.bms_err_code_u64:016X}", f"0x{d.bms_err_code_u64:016X}"),

            # Page 11
            "dcac_in_v": (f"{d.ac_in_volt/10:.1f} V", f"0x{d.ac_in_volt:04X}"),
            "dcac_in_i": (f"{d.ac_in_curr/10:.1f} A", f"0x{d.ac_in_curr:04X}"),
            "dcac_in_p": (f"{d.ac_in_pwr} W", f"0x{d.ac_in_pwr:04X}"),
            "dcac_in_f": (f"{d.ac_in_freq/10:.1f} Hz", f"0x{d.ac_in_freq:04X}"),
            "dcac_out_v": (f"{d.ac_out_volt/10:.1f} V", f"0x{d.ac_out_volt:04X}"),
            "dcac_out_i": (f"{d.ac_out_curr/10:.1f} A", f"0x{d.ac_out_curr:04X}"),
            "dcac_out_p": (f"{d.ac_out_pwr} W", f"0x{d.ac_out_pwr:04X}"),
            "dcac_out_f": (f"{d.ac_out_freq/10:.1f} Hz", f"0x{d.ac_out_freq:04X}"),
            "dcac_chg_p": (f"{d.dcac_chg_pwr_set} W", f"0x{d.dcac_chg_pwr_set:04X}"),
            "dcac_max_in_p": ("2000 W", "0x07D0"),
            "dcac_tmax": ("35 ℃", "0x0023"),
            "dcac_ustate": ("0x0100 (逆变放电)", "0x0100"),

            # Page 12
            "mppt_in_v": (f"{d.pv_volt/10:.1f} V", f"0x{d.pv_volt:04X}"),
            "mppt_in_i": (f"{d.pv_curr/100:.2f} A", f"0x{d.pv_curr:04X}"),
            "mppt_in_p": (f"{d.pv_pwr/10:.1f} W", f"0x{d.pv_pwr:04X}"),
            "mppt_out_v": (f"{d.bat_volt/100:.2f} V", f"0x{d.bat_volt:04X}"),
            "mppt_out_i": (f"{(d.pv_pwr*10//max(d.bat_volt,1))/100:.2f} A", "-"),
            "mppt_out_p": (f"{d.pv_pwr/10:.1f} W", f"0x{d.pv_pwr:04X}"),
            "mppt_set_p": (f"{d.mppt_chg_pwr_set} W", f"0x{d.mppt_chg_pwr_set:04X}"),
            "mppt_mode": ("1 (PV太阳能模式)", "0x01"),
            "mppt_tmax": ("38 ℃", "0x0026"),

            # Page 13
            "usb_out_p": (f"{d.usb_total_pwr} W", f"0x{d.usb_total_pwr:04X}"),
            "usb_pd_p": (f"{d.usb_typec_pwr} W", f"0x{d.usb_typec_pwr:04X}"),
            "usb_wc_p": (f"{d.usb_wireless_pwr} W", f"0x{d.usb_wireless_pwr:04X}"),
            "usb_in_v": (f"{d.usb_in_volt/10:.1f} V", f"0x{d.usb_in_volt:04X}"),
            "usb_in_i": (f"{d.usb_in_curr/10:.1f} A", f"0x{d.usb_in_curr:04X}"),
            "usb_tmax": (f"{d.usb_temp} ℃", f"0x{d.usb_temp:04X}"),

            # Page 14
            "dc_out_v": (f"{d.dc_out_volt/10:.1f} V", f"0x{d.dc_out_volt:04X}"),
            "dc_out_i": (f"{d.dc_out_curr/10:.1f} A", f"0x{d.dc_out_curr:04X}"),
            "dc_pwr": (f"{d.dc_total_pwr} W", f"0x{d.dc_total_pwr:04X}"),
            "dc_in_v": (f"{d.dc_in_volt/10:.1f} V", f"0x{d.dc_in_volt:04X}"),
            "dc_in_i": (f"{d.dc_in_curr/10:.1f} A", f"0x{d.dc_in_curr:04X}"),
            "dc_tmax": (f"{d.dc_temp} ℃", f"0x{d.dc_temp:04X}"),

            # Page 15
            "sys_pin": (f"{tot_pin} W", f"0x{tot_pin:04X}"),
            "sys_pout": (f"{tot_pout} W", f"0x{tot_pout:04X}"),
            "sys_vmax": (f"{d.sys_bus_volt_max/10:.1f} V", f"0x{d.sys_bus_volt_max:04X}"),
            "sys_vmin": (f"{d.sys_bus_volt_min/10:.1f} V", f"0x{d.sys_bus_volt_min:04X}"),
            "sys_tmax": (f"{d.sys_temp_max} ℃", f"0x{d.sys_temp_max:04X}"),
            "sys_tmin": (f"{d.sys_temp_min} ℃", f"0x{d.sys_temp_min:04X}"),
            "sys_board_t": (f"{d.sys_temp_board} ℃", f"0x{d.sys_temp_board:04X}"),
            "sys_mppt_set": (f"{d.mppt_chg_pwr_set} W", f"0x{d.mppt_chg_pwr_set:04X}"),
            "sys_dcac_set": (f"{d.dcac_chg_pwr_set} W", f"0x{d.dcac_chg_pwr_set:04X}"),

            # Page 17
            "ver_main_sw": (d.main_sw_ver, "-"),
            "ver_main_hw": (d.main_hw_ver, "-"),
            "ver_bms_sw": (d.bms_sw_ver, "-"),
            "ver_bms_hw": (d.bms_hw_ver, "-"),
            "set_cali_adc": ("100", "0x0064"),
            "set_print_mask": (f"0x{d.print_log_mask:08X}", f"0x{d.print_log_mask:08X}"),

            # Page 18
            "err_sys": (f"0x{d.sys_err_code:04X}" + (" (正常)" if d.sys_err_code == 0 else " (存在告警)"), f"0x{d.sys_err_code:04X}"),
            "err_bms": (f"0x{d.bms_err_code_u64:016X}", f"0x{d.bms_err_code_u64:016X}"),
            "err_dcac": (f"0x{d.dcac_err_code_u32:08X}", f"0x{d.dcac_err_code_u32:08X}"),
            "err_mppt": (f"0x{d.mppt_err_code_u32:08X}", f"0x{d.mppt_err_code_u32:08X}"),
            "err_usb": (f"0x{d.usb_err_bit:02X}", f"0x{d.usb_err_bit:02X}"),
            "err_dc": (f"0x{d.dc_err_bit:02X}", f"0x{d.dc_err_bit:02X}"),
            "err_cnt": (f"{d.get_active_alarm_count()} 个", f"{d.get_active_alarm_count()}"),
        }

        for item_id, (val_str, raw_str) in updates.items():
            try:
                cur_vals = list(self.tree_inspect.item(item_id, "values"))
                if len(cur_vals) >= 4:
                    cur_vals[0] = val_str
                    cur_vals[3] = raw_str
                    self.tree_inspect.item(item_id, values=cur_vals)
            except Exception:
                pass
