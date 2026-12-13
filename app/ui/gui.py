# -*- coding: utf-8 -*-
"""
gui.py - 百酷设备协议模拟器现代工程控制台

顶部深色状态栏 + 分组配置工具条 + 可拖拽左右分栏（左侧可滚动控制与 KPI 卡片、
右侧多标签工作台：通信报文监视 / 实时数据检视 / 记忆参数 / 诊断调试 / 实验台上位机）。
所有数值均取自引擎与状态模型，不硬编码协议字段。
"""

from __future__ import annotations

from collections import deque
import queue
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from ..protocol.common import DevState, InOutState
from ..simulator.device import VirtualDeviceState
from ..simulator.engine import BaikuSimulatorEngine, DEV_STATE_CN, IO_STATE_CN
from ..simulator.profile import (
    DEVICE_BMS, DEVICE_HOST, DEVICE_MPPT, LINK_EXTERNAL, LINK_INTERNAL,
    ROLE_MASTER, ROLE_SLAVE, VERSION_CHOICES, build_profile,
)
from ..transport import DemoTransport, SerialTransport, TcpTransport, parse_endpoint
from .host_ui import HostTesterFrame
from .theme import (
    COLORS, FONT_KPI, FONT_MONO, FONT_MONO_BOLD, FONT_SECTION, FONT_SMALL,
    FONT_UI, FONT_UI_BOLD, apply_theme, configure_log_tags, make_badge,
    make_card, pad_display,
)

BAUD_CHOICES = ['9600', '19200', '38400', '57600', '115200', '230400', '460800']
DIRECTIONS = ('全部', 'RX', 'TX', 'PUSH', 'SYS')
SCENARIOS = [
    ('放电 1500W', 'discharge_1500w'),
    ('微光平衡', 'micro_balance'),
    ('快速充电', 'fast_charge'),
    ('零功率待机', 'standby_zero'),
]
FAULTS = [
    ('系统过温', 'sys_ot'), ('BMS 故障', 'bms_fault'),
    ('DCAC 故障', 'dcac_fault'), ('MPPT 故障', 'mppt_fault'),
    ('USB 故障', 'usb_fault'), ('DC 故障', 'dc_fault'),
    ('单体过压', 'cell_ov'), ('单体欠压', 'cell_uv'),
]
SWITCHES_BY_DEVICE = {
    DEVICE_HOST: [
        ('系统总控', 0x00, 'sys_state', 'dev'),
        ('USB 输出', 0x01, 'usb_state', 'dev'),
        ('照明 LED', 0x02, 'led_state', 'dev'),
        ('逆变放电', 0x03, 'dcac_dischg_state', 'io'),
        ('DC 12V', 0x04, 'dc_state', 'dev'),
        ('逆变充电', 0x05, 'dcac_chg_state', 'io'),
    ],
    DEVICE_BMS: [
        ('系统总控', 0x00, 'sys_state', 'dev'),
        ('充电 MOS', 0x0A, 'chg_mos_state', 'io'),
        ('放电 MOS', 0x0B, 'dsg_mos_state', 'io'),
        ('限流模块', 0x08, 'limit_curr_on', 'bool'),
        ('热管理', 0x09, 'thermal_state', 'dev'),
    ],
    DEVICE_MPPT: [
        ('MPPT 设备', 0x06, 'mppt_state', 'dev'),
        ('充电 MOS', 0x0A, 'chg_mos_state', 'io'),
        ('放电 MOS', 0x0B, 'dsg_mos_state', 'io'),
        ('限流模块', 0x08, 'limit_curr_on', 'bool'),
        ('0xEE 绘图', -1, 'mppt_plot_enabled', 'plot'),
    ],
}
OTA_STATE_CN = {0: '空闲', 1: '等待协商 (BOOT)', 2: '固件接收中'}
CALIB_STATE_CN = {0: '正常', 1: '待机开路', 2: '步进运行', 3: '安全锁定'}
BAL_MODE_CN = {0: '自动', 1: '跳过静置', 2: '手动调试', 3: '强制关闭'}


class BaikuSimulatorGUI:
    def __init__(self, root: tk.Tk, lab_mode: bool = False):
        self.root = root
        self.lab_mode = lab_mode
        self.host_tester = None
        self._host_popup = None
        self._host_popup_frame = None
        self._drain_after = None
        self._tick_after = None

        self.root.title('百酷设备协议模拟器' + (' · 实验台' if lab_mode else ''))
        self.root.geometry('1360x820')
        self.root.minsize(1060, 640)
        apply_theme(self.root)

        self.device = VirtualDeviceState()
        self.profile = build_profile(DEVICE_HOST, 'v2')
        self.engine = BaikuSimulatorEngine(self.profile, self.device)
        self.engine.log_callback = self._on_log

        self.transport = None
        self.transport_lock = threading.Lock()
        self.reader_stop = threading.Event()
        self.reader_thread = None
        self.log_queue: queue.Queue = queue.Queue()
        self.log_records: deque = deque(maxlen=2000)

        self.direction_filter = '全部'
        self.rx_count = 0
        self.tx_count = 0
        self.push_count = 0
        self.active_scenario = None
        self._inspect_sig = None

        self.fault_vars: dict[str, tk.BooleanVar] = {}
        self.scenario_btns: dict[str, ttk.Button] = {}
        self.switch_btns: dict[int, tk.Button] = {}
        self._switch_device = None
        self._extra_device = None
        self.mem_cache: list = []

        self._build_header()
        self._build_config_bar()
        self._build_body()
        self._build_status_bar()

        self._on_transport_changed()
        self._refresh_role_link()
        self._refresh_profile_status()
        self._rebuild_device_panels()
        self._refresh_mem()
        self._update_switch_buttons()

        if self.lab_mode:
            self._start_lab()
        else:
            self._auto_start_tcp()

        self.root.protocol('WM_DELETE_WINDOW', self._on_close)
        self._drain_after = self.root.after(60, self._drain_logs)
        self._tick_panels()

    # ==================================================================
    # 顶部深色状态栏 + 分组配置条
    # ==================================================================
    def _build_header(self):
        c = COLORS
        header = tk.Frame(self.root, bg=c['header_bg'], height=48)
        header.pack(fill='x')
        header.pack_propagate(False)

        left = tk.Frame(header, bg=c['header_bg'])
        left.pack(side='left', padx=14, fill='y')
        tk.Label(left, text='百酷设备协议模拟器', bg=c['header_bg'], fg=c['header_fg'],
                 font=('Microsoft YaHei UI', 11, 'bold')).pack(side='left', pady=10)
        mode_text = '实验台模式' if self.lab_mode else '仿真控制台'
        make_badge(left, mode_text, '#1E293B', '#93C5FD', padx=8, pady=2).pack(side='left', padx=(10, 0))

        self.link_badge = make_badge(left, '○ 未连接', '#1E293B', '#94A3B8', padx=10, pady=2)
        self.link_badge.pack(side='left', padx=(12, 0))

        self.alarm_badge = make_badge(left, '✓ 系统正常', '#064E3B', '#6EE7B7', padx=10, pady=2)
        self.alarm_badge.pack(side='left', padx=(8, 0))

        right = tk.Frame(header, bg=c['header_bg'])
        right.pack(side='right', padx=14, fill='y')
        if not self.lab_mode:
            ttk.Button(right, text='打开上位机测试', style='Header.TButton',
                       command=self._open_host_popup).pack(side='right', pady=10)

    def _build_config_bar(self):
        c = COLORS
        wrap = tk.Frame(self.root, bg=c['surface'])
        wrap.pack(fill='x')

        bar = tk.Frame(wrap, bg=c['surface'])
        bar.pack(fill='x', padx=12, pady=8)

        # 左侧组：通信链路
        link_grp = tk.Frame(bar, bg=c['surface'])
        link_grp.pack(side='left')
        tk.Label(link_grp, text='通信链路', bg=c['surface'], fg=c['text_muted'],
                 font=FONT_SMALL).pack(side='left', padx=(0, 8))

        self.transport_var = tk.StringVar(value='tcp')
        self.transport_box = ttk.Combobox(link_grp, textvariable=self.transport_var, width=8,
                                          state='readonly',
                                          values=['tcp', 'serial', 'virtual', 'demo'])
        self.transport_box.pack(side='left', padx=(0, 8))
        self.transport_box.bind('<<ComboboxSelected>>', lambda _e: self._on_transport_changed())

        self.port_label = ttk.Label(link_grp, text='监听地址', style='Card.TLabel')
        self.port_label.pack(side='left', padx=(0, 4))
        self.port_var = tk.StringVar(value='127.0.0.1:7000')
        self.port_box = ttk.Combobox(link_grp, textvariable=self.port_var, width=16,
                                     values=self._ports())
        self.port_box.pack(side='left', padx=(0, 4))

        self.refresh_btn = ttk.Button(link_grp, text='刷新', width=5, command=self._refresh_ports)
        self.baud_label = ttk.Label(link_grp, text='波特率', style='Card.TLabel')
        self.baud_var = tk.StringVar(value='115200')
        self.baud_box = ttk.Combobox(link_grp, textvariable=self.baud_var, width=8,
                                     values=BAUD_CHOICES)

        self.conn_btn = ttk.Button(link_grp, text='启动 TCP', width=10, style='Primary.TButton',
                                   command=self._toggle_link)
        self.conn_btn.pack(side='left', padx=(6, 0))

        # 分隔线
        tk.Frame(bar, bg=c['border_soft'], width=1, height=24).pack(side='left', padx=14)

        # 右侧组：协议 Profile
        prof_grp = tk.Frame(bar, bg=c['surface'])
        prof_grp.pack(side='left')
        tk.Label(prof_grp, text='协议配置', bg=c['surface'], fg=c['text_muted'],
                 font=FONT_SMALL).pack(side='left', padx=(0, 8))

        ttk.Label(prof_grp, text='设备', style='Card.TLabel').pack(side='left')
        self.device_var = tk.StringVar(value=DEVICE_HOST)
        dev_box = ttk.Combobox(prof_grp, textvariable=self.device_var, width=7, state='readonly',
                               values=[DEVICE_HOST, DEVICE_BMS, DEVICE_MPPT])
        dev_box.pack(side='left', padx=(4, 8))
        dev_box.bind('<<ComboboxSelected>>', lambda _e: self._refresh_versions())

        ttk.Label(prof_grp, text='版本', style='Card.TLabel').pack(side='left')
        self.version_var = tk.StringVar(value='v2')
        self.version_box = ttk.Combobox(prof_grp, textvariable=self.version_var, width=6,
                                        state='readonly', values=VERSION_CHOICES[DEVICE_HOST])
        self.version_box.pack(side='left', padx=(4, 8))
        self.version_box.bind('<<ComboboxSelected>>', lambda _e: self._on_version_changed())

        ttk.Label(prof_grp, text='角色', style='Card.TLabel').pack(side='left')
        self.role_var = tk.StringVar(value=ROLE_MASTER)
        self.role_box = ttk.Combobox(prof_grp, textvariable=self.role_var, width=7,
                                     state='disabled', values=[ROLE_MASTER])
        self.role_box.pack(side='left', padx=(4, 8))
        self.role_box.bind('<<ComboboxSelected>>', lambda _e: self._on_role_changed())

        ttk.Label(prof_grp, text='链路', style='Card.TLabel').pack(side='left')
        self.link_var = tk.StringVar(value=LINK_EXTERNAL)
        self.link_box = ttk.Combobox(prof_grp, textvariable=self.link_var, width=8,
                                     state='disabled', values=[LINK_EXTERNAL])
        self.link_box.pack(side='left', padx=(4, 8))
        self.link_box.bind('<<ComboboxSelected>>', lambda _e: self._apply_profile())

        ttk.Label(prof_grp, text='OTA', style='Card.TLabel').pack(side='left')
        self.ota_var = tk.StringVar(value='v1.1')
        ota_box = ttk.Combobox(prof_grp, textvariable=self.ota_var, width=5, state='readonly',
                               values=['v1.1', 'v1'])
        ota_box.pack(side='left', padx=(4, 8))
        ota_box.bind('<<ComboboxSelected>>', lambda _e: self._apply_profile())

        self.quirks_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(prof_grp, text='实装偏差', variable=self.quirks_var,
                        command=self._apply_profile).pack(side='left', padx=(2, 0))

        tk.Frame(wrap, bg=c['border_soft'], height=1).pack(fill='x')

    # ==================================================================
    # 主体可拖拽左右分栏
    # ==================================================================
    def _build_body(self):
        c = COLORS
        paned = ttk.PanedWindow(self.root, orient='horizontal')
        paned.pack(fill='both', expand=True, padx=10, pady=(10, 6))

        # 左侧可滚动控制边栏
        left_shell = tk.Frame(paned, bg=c['bg'], width=368)
        paned.add(left_shell, weight=0)
        self._build_scrollable_left(left_shell)

        # 右侧多标签工作区
        right_shell = tk.Frame(paned, bg=c['bg'])
        paned.add(right_shell, weight=1)
        self._build_tabs(right_shell)

    def _build_scrollable_left(self, parent):
        c = COLORS
        canvas = tk.Canvas(parent, bg=c['bg'], highlightthickness=0, bd=0, width=352)
        vscroll = ttk.Scrollbar(parent, orient='vertical', command=canvas.yview)
        canvas.configure(yscrollcommand=vscroll.set)

        vscroll.pack(side='right', fill='y')
        canvas.pack(side='left', fill='both', expand=True)

        inner = tk.Frame(canvas, bg=c['bg'])
        win_id = canvas.create_window((0, 0), window=inner, anchor='nw')

        def _sync_scroll(_e=None):
            canvas.configure(scrollregion=canvas.bbox('all'))

        def _sync_width(e):
            canvas.itemconfigure(win_id, width=e.width)

        inner.bind('<Configure>', _sync_scroll)
        canvas.bind('<Configure>', _sync_width)

        def _on_wheel(e):
            canvas.yview_scroll(int(-1 * (e.delta / 120)), 'units')

        canvas.bind('<Enter>', lambda _e: canvas.bind_all('<MouseWheel>', _on_wheel))
        canvas.bind('<Leave>', lambda _e: canvas.unbind_all('<MouseWheel>'))

        self._build_left_cards(inner)

    def _build_left_cards(self, parent):
        c = COLORS

        # 1. 运行概览 KPI 卡片
        ov_card, ov_body = make_card(parent, pad=(10, 8))
        ov_card.pack(fill='x', padx=(0, 6), pady=(0, 6))

        ov_head = tk.Frame(ov_body, bg=c['surface'])
        ov_head.pack(fill='x', pady=(0, 6))
        tk.Label(ov_head, text='实时运行概览', bg=c['surface'], fg=c['text'],
                 font=FONT_SECTION).pack(side='left')
        self.flow_badge = make_badge(ov_head, '⚡ 充电中', c['success_soft'], c['success_text'])
        self.flow_badge.pack(side='right', padx=(4, 0))
        self.sys_state_badge = make_badge(ov_head, '工作', c['primary_soft'], c['primary'])
        self.sys_state_badge.pack(side='right')

        kpi_grid = tk.Frame(ov_body, bg=c['surface'])
        kpi_grid.pack(fill='x')
        kpi_grid.columnconfigure(0, weight=1, uniform='kpi')
        kpi_grid.columnconfigure(1, weight=1, uniform='kpi')

        self.ov_labels: dict[str, tk.Label] = {}
        kpi_defs = [
            ('volt', '电池总压', 0, 0),
            ('curr', '电池总流', 0, 1),
            ('pin', '整机输入', 1, 0),
            ('pout', '整机输出', 1, 1),
        ]
        for key, title, r, col in kpi_defs:
            tile = tk.Frame(kpi_grid, bg=c['surface_alt'], highlightbackground=c['border_soft'],
                            highlightthickness=1, padx=9, pady=5)
            tile.grid(row=r, column=col, sticky='nsew',
                      padx=(0, 4) if col == 0 else (4, 0),
                      pady=(0, 5) if r == 0 else (0, 0))
            tk.Label(tile, text=title, bg=c['surface_alt'], fg=c['text_muted'],
                     font=FONT_SMALL).pack(anchor='w')
            val = tk.Label(tile, text='-', bg=c['surface_alt'], fg=c['text'], font=FONT_KPI)
            val.pack(anchor='w', pady=(1, 0))
            self.ov_labels[key] = val

        # SOC 进度条
        soc_box = tk.Frame(ov_body, bg=c['surface'])
        soc_box.pack(fill='x', pady=(7, 0))
        soc_top = tk.Frame(soc_box, bg=c['surface'])
        soc_top.pack(fill='x')
        tk.Label(soc_top, text='电池剩余电量 (SOC)', bg=c['surface'], fg=c['text_sub'],
                 font=FONT_SMALL).pack(side='left')
        self.ov_labels['soc'] = tk.Label(soc_top, text=f'{self.device.soc} %',
                                         bg=c['surface'], fg=c['success'], font=FONT_MONO_BOLD)
        self.ov_labels['soc'].pack(side='right')
        self.soc_bar = ttk.Progressbar(soc_box, maximum=100, value=self.device.soc,
                                       style='Success.Horizontal.TProgressbar')
        self.soc_bar.pack(fill='x', pady=(3, 0))

        # 2. 典型工况
        scen_card, scen_body = make_card(parent, '典型工况快捷切换', '一键设定功率', pad=(10, 7))
        scen_card.pack(fill='x', padx=(0, 6), pady=(0, 6))
        scen_body.columnconfigure(0, weight=1, uniform='sc')
        scen_body.columnconfigure(1, weight=1, uniform='sc')
        for i, (text, key) in enumerate(SCENARIOS):
            btn = ttk.Button(scen_body, text=text, style='Chip.TButton',
                             command=lambda k=key: self._apply_scenario(k))
            btn.grid(row=i // 2, column=i % 2, sticky='ew',
                     padx=(0, 4) if i % 2 == 0 else (4, 0),
                     pady=(0, 5) if i < 2 else (0, 0))
            self.scenario_btns[key] = btn

        # 3. 电池与并机调节
        bat_card, bat_body = make_card(parent, '电池与并机调节', pad=(10, 7))
        bat_card.pack(fill='x', padx=(0, 6), pady=(0, 6))
        bat_body.columnconfigure(1, weight=1)

        tk.Label(bat_body, text='SOC 设定', bg=c['surface'], fg=c['text_sub'],
                 font=FONT_UI).grid(row=0, column=0, sticky='w', padx=(0, 8))
        self.soc_var = tk.IntVar(value=self.device.soc)
        ttk.Scale(bat_body, from_=0, to=100, variable=self.soc_var, orient='horizontal',
                  command=lambda _v: self._on_soc()).grid(row=0, column=1, sticky='ew')
        self.soc_readout = tk.Label(bat_body, text=f'{self.device.soc}%', width=5, anchor='e',
                                    bg=c['surface'], fg=c['text'], font=FONT_MONO_BOLD)
        self.soc_readout.grid(row=0, column=2, sticky='e', padx=(6, 0))

        tk.Label(bat_body, text='并机总数', bg=c['surface'], fg=c['text_sub'],
                 font=FONT_UI).grid(row=1, column=0, sticky='w', padx=(0, 8), pady=(6, 0))
        para_row = tk.Frame(bat_body, bg=c['surface'])
        para_row.grid(row=1, column=1, columnspan=2, sticky='ew', pady=(6, 0))
        self.slave_var = tk.IntVar(value=1)
        spin = ttk.Spinbox(para_row, from_=1, to=16, width=6, textvariable=self.slave_var,
                           command=self._on_slaves)
        spin.pack(side='left')
        spin.bind('<Return>', lambda _e: self._on_slaves())
        spin.bind('<FocusOut>', lambda _e: self._on_slaves())
        self.para_hint = tk.Label(para_row, text='1 主 0 从', bg=c['surface'],
                                  fg=c['text_muted'], font=FONT_SMALL)
        self.para_hint.pack(side='left', padx=(8, 0))

        self.auto_tick_var = tk.BooleanVar(value=self.device.auto_tick_enabled)
        ttk.Checkbutton(bat_body, text='自动演化（纹波与功率联动）',
                        variable=self.auto_tick_var,
                        command=self._on_auto_tick).grid(
            row=2, column=0, columnspan=3, sticky='w', pady=(6, 0))

        self.device_extra_frame = tk.Frame(bat_body, bg=c['surface'])
        self.device_extra_frame.grid(row=3, column=0, columnspan=3, sticky='ew', pady=(6, 0))

        # 4. 开关控制（按设备角色动态切换，带实时状态色）
        sw_card, self.sw_body = make_card(parent, '模块开关控制', '点击切换状态', pad=(10, 7))
        sw_card.pack(fill='x', padx=(0, 6), pady=(0, 6))
        self.sw_body.columnconfigure(0, weight=1, uniform='sw')
        self.sw_body.columnconfigure(1, weight=1, uniform='sw')

        # 5. 故障注入
        flt_card, flt_body = make_card(parent, '故障注入', '勾选即时生效', pad=(10, 7))
        flt_card.pack(fill='x', padx=(0, 6), pady=(0, 6))
        flt_body.columnconfigure(0, weight=1, uniform='fl')
        flt_body.columnconfigure(1, weight=1, uniform='fl')
        for i, (text, key) in enumerate(FAULTS):
            var = tk.BooleanVar(value=False)
            self.fault_vars[key] = var
            ttk.Checkbutton(
                flt_body, text=text, variable=var,
                command=lambda k=key, v=var: self._on_fault_toggle(k, v),
            ).grid(row=i // 2, column=i % 2, sticky='w', pady=2)
        ttk.Button(flt_body, text='清除全部故障', style='SoftDanger.TButton',
                   command=self._clear_faults).grid(row=4, column=0, columnspan=2,
                                                    sticky='ew', pady=(8, 0))

    # ==================================================================
    # 右侧多标签工作区
    # ==================================================================
    def _build_tabs(self, parent):
        c = COLORS
        nb = ttk.Notebook(parent)
        nb.pack(fill='both', expand=True)

        # ---- Tab 1: 通信报文监视 ----
        tab1 = tk.Frame(nb, bg=c['surface'])
        nb.add(tab1, text=' 通信报文监视 ')
        self._build_log_tab(tab1)

        # ---- Tab 2: 实时数据检视 ----
        tab2 = tk.Frame(nb, bg=c['surface'])
        nb.add(tab2, text=' 实时数据检视 ')
        self._build_inspect_tab(tab2)

        # ---- Tab 3: 记忆参数 ----
        tab3 = tk.Frame(nb, bg=c['surface'])
        nb.add(tab3, text=' 记忆参数 ')
        self._build_mem_tab(tab3)

        # ---- Tab 4: 诊断与调试 ----
        tab4 = tk.Frame(nb, bg=c['bg'])
        nb.add(tab4, text=' 诊断（OTA / 日志 / 健康） ')
        self._build_diag_tab(tab4)

        # ---- Tab 5 (可选): 实验台上位机 ----
        if self.lab_mode:
            tab_host = tk.Frame(nb, bg=c['bg'])
            nb.add(tab_host, text=' 上位机测试 ')
            self.host_tester = HostTesterFrame(
                tab_host, profile_getter=lambda: self.profile, embedded=True)
            self.host_tester.pack(fill='both', expand=True)
            nb.select(tab_host)

        self.notebook = nb

    def _build_log_tab(self, parent):
        c = COLORS
        ctrl = tk.Frame(parent, bg=c['surface'])
        ctrl.pack(fill='x', padx=10, pady=8)

        ttk.Label(ctrl, text='方向', style='Card.TLabel').pack(side='left')
        self.dir_var = tk.StringVar(value='全部')
        dir_box = ttk.Combobox(ctrl, textvariable=self.dir_var, width=6, state='readonly',
                               values=DIRECTIONS)
        dir_box.pack(side='left', padx=(4, 10))
        dir_box.bind('<<ComboboxSelected>>', lambda _e: self._on_log_filter_changed())

        ttk.Label(ctrl, text='搜索', style='Card.TLabel').pack(side='left')
        self.log_search_var = tk.StringVar(value='')
        search_entry = ttk.Entry(ctrl, textvariable=self.log_search_var, width=18)
        search_entry.pack(side='left', padx=(4, 10))
        self.log_search_var.trace_add('write', lambda *_a: self._rebuild_log_view())

        self.show_hex_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(ctrl, text='显示 HEX', variable=self.show_hex_var,
                        command=self._rebuild_log_view).pack(side='left', padx=(0, 8))

        self.pause_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(ctrl, text='暂停滚动', variable=self.pause_var,
                        command=self._on_pause_toggled).pack(side='left', padx=(0, 10))

        ttk.Button(ctrl, text='清空', width=6, command=self._clear_log).pack(side='left', padx=(0, 4))
        ttk.Button(ctrl, text='导出日志', width=9, command=self._export_log).pack(side='left')

        # 右侧彩色计数器徽标
        self.push_pill = make_badge(ctrl, 'PUSH 0', '#F3E8FF', '#7E22CE')
        self.push_pill.pack(side='right', padx=(4, 0))
        self.tx_pill = make_badge(ctrl, 'TX 0', c['success_soft'], c['success_text'])
        self.tx_pill.pack(side='right', padx=(4, 0))
        self.rx_pill = make_badge(ctrl, 'RX 0', c['primary_soft'], c['primary'])
        self.rx_pill.pack(side='right')

        tk.Frame(parent, bg=c['border_soft'], height=1).pack(fill='x')

        term_wrap = tk.Frame(parent, bg=c['term_bg'])
        term_wrap.pack(fill='both', expand=True)
        self.log_text = tk.Text(term_wrap, wrap='none', state='disabled')
        configure_log_tags(self.log_text)
        yscroll = ttk.Scrollbar(term_wrap, orient='vertical', command=self.log_text.yview)
        xscroll = ttk.Scrollbar(term_wrap, orient='horizontal', command=self.log_text.xview)
        self.log_text.configure(yscrollcommand=yscroll.set, xscrollcommand=xscroll.set)

        self.log_text.grid(row=0, column=0, sticky='nsew')
        yscroll.grid(row=0, column=1, sticky='ns')
        xscroll.grid(row=1, column=0, sticky='ew')
        term_wrap.rowconfigure(0, weight=1)
        term_wrap.columnconfigure(0, weight=1)

    def _build_inspect_tab(self, parent):
        c = COLORS
        bar = tk.Frame(parent, bg=c['surface'])
        bar.pack(fill='x', padx=10, pady=8)

        self.only_relevant_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(bar, text='仅显示当前设备相关分组', variable=self.only_relevant_var,
                        command=self._force_rebuild_inspect).pack(side='left')
        ttk.Button(bar, text='全部展开', width=9,
                   command=lambda: self._toggle_inspect_groups(True)).pack(side='left', padx=(10, 4))
        ttk.Button(bar, text='全部折叠', width=9,
                   command=lambda: self._toggle_inspect_groups(False)).pack(side='left')
        self.inspect_ts_label = tk.Label(bar, text='每 500ms 就地刷新', bg=c['surface'],
                                         fg=c['text_muted'], font=FONT_SMALL)
        self.inspect_ts_label.pack(side='right')

        tk.Frame(parent, bg=c['border_soft'], height=1).pack(fill='x')

        wrap = tk.Frame(parent, bg=c['surface'])
        wrap.pack(fill='both', expand=True)
        self.inspect_tree = ttk.Treeview(wrap, columns=('value', 'offset'), show='tree headings')
        self.inspect_tree.heading('#0', text='数据点', anchor='w')
        self.inspect_tree.heading('value', text='实时数值', anchor='w')
        self.inspect_tree.heading('offset', text='协议位置', anchor='w')
        self.inspect_tree.column('#0', width=260, minwidth=160)
        self.inspect_tree.column('value', width=260, minwidth=140)
        self.inspect_tree.column('offset', width=160, minwidth=100)
        self.inspect_tree.tag_configure('group', background='#EFF6FF', foreground=c['primary'],
                                        font=FONT_UI_BOLD)
        self.inspect_tree.tag_configure('even', background=c['surface'])
        self.inspect_tree.tag_configure('odd', background=c['surface_alt'])

        ys = ttk.Scrollbar(wrap, orient='vertical', command=self.inspect_tree.yview)
        xs = ttk.Scrollbar(wrap, orient='horizontal', command=self.inspect_tree.xview)
        self.inspect_tree.configure(yscrollcommand=ys.set, xscrollcommand=xs.set)
        self.inspect_tree.grid(row=0, column=0, sticky='nsew')
        ys.grid(row=0, column=1, sticky='ns')
        xs.grid(row=1, column=0, sticky='ew')
        wrap.rowconfigure(0, weight=1)
        wrap.columnconfigure(0, weight=1)

    def _build_mem_tab(self, parent):
        c = COLORS
        bar = tk.Frame(parent, bg=c['surface'])
        bar.pack(fill='x', padx=10, pady=8)

        ttk.Button(bar, text='刷新', width=7, command=self._refresh_mem).pack(side='left')
        ttk.Button(bar, text='编辑选中项', style='Primary.TButton',
                   command=self._edit_mem).pack(side='left', padx=(6, 10))
        ttk.Label(bar, text='筛选', style='Card.TLabel').pack(side='left')
        self.mem_search_var = tk.StringVar(value='')
        ttk.Entry(bar, textvariable=self.mem_search_var, width=18).pack(side='left', padx=(4, 10))
        self.mem_search_var.trace_add('write', lambda *_a: self._render_mem_tree())

        self.mem_count_label = tk.Label(bar, text='', bg=c['surface'], fg=c['text_muted'],
                                        font=FONT_SMALL)
        self.mem_count_label.pack(side='right')
        tk.Label(bar, text='提示：双击 RW 行可直接编辑十六进制', bg=c['surface'],
                 fg=c['text_muted'], font=FONT_SMALL).pack(side='left')

        tk.Frame(parent, bg=c['border_soft'], height=1).pack(fill='x')

        wrap = tk.Frame(parent, bg=c['surface'])
        wrap.pack(fill='both', expand=True)
        self.mem_tree = ttk.Treeview(wrap, columns=('len', 'rw', 'hex'), show='tree headings')
        self.mem_tree.heading('#0', text='模块 / 对象 / 项目', anchor='w')
        self.mem_tree.heading('len', text='字节', anchor='center')
        self.mem_tree.heading('rw', text='权限', anchor='center')
        self.mem_tree.heading('hex', text='数据内容 (HEX)', anchor='w')
        self.mem_tree.column('#0', width=260, minwidth=180)
        self.mem_tree.column('len', width=64, minwidth=50, anchor='center')
        self.mem_tree.column('rw', width=64, minwidth=50, anchor='center')
        self.mem_tree.column('hex', width=480, minwidth=220)
        self.mem_tree.tag_configure('rw_even', background=c['surface'])
        self.mem_tree.tag_configure('rw_odd', background=c['surface_alt'])
        self.mem_tree.tag_configure('ro_even', background=c['surface'], foreground=c['text_muted'])
        self.mem_tree.tag_configure('ro_odd', background=c['surface_alt'], foreground=c['text_muted'])

        ys = ttk.Scrollbar(wrap, orient='vertical', command=self.mem_tree.yview)
        xs = ttk.Scrollbar(wrap, orient='horizontal', command=self.mem_tree.xview)
        self.mem_tree.configure(yscrollcommand=ys.set, xscrollcommand=xs.set)
        self.mem_tree.grid(row=0, column=0, sticky='nsew')
        ys.grid(row=0, column=1, sticky='ns')
        xs.grid(row=1, column=0, sticky='ew')
        wrap.rowconfigure(0, weight=1)
        wrap.columnconfigure(0, weight=1)
        self.mem_tree.bind('<Double-1>', lambda _e: self._edit_mem())

    def _build_diag_tab(self, parent):
        c = COLORS
        grid = tk.Frame(parent, bg=c['bg'])
        grid.pack(fill='both', expand=True, padx=10, pady=10)
        grid.columnconfigure(0, weight=1, uniform='diag')
        grid.columnconfigure(1, weight=1, uniform='diag')
        grid.rowconfigure(0, weight=1, uniform='diagr')
        grid.rowconfigure(1, weight=1, uniform='diagr')

        # (0, 0) 固件升级 (OTA)
        ota_card, ota_body = make_card(grid, '固件升级 (OTA)', '0xC0 ~ 0xC8', pad=(14, 12))
        ota_card.grid(row=0, column=0, sticky='nsew', padx=(0, 6), pady=(0, 6))

        ota_top = tk.Frame(ota_body, bg=c['surface'])
        ota_top.pack(fill='x')
        self.ota_state_badge = make_badge(ota_top, '空闲', c['neutral_soft'], c['neutral_text'])
        self.ota_state_badge.pack(side='left')
        self.ota_pct_label = tk.Label(ota_top, text='0.0%', bg=c['surface'],
                                      fg=c['primary'], font=FONT_MONO_BOLD)
        self.ota_pct_label.pack(side='right')

        self.ota_bar = ttk.Progressbar(ota_body, maximum=100,
                                       style='Primary.Horizontal.TProgressbar')
        self.ota_bar.pack(fill='x', pady=(8, 6))
        self.ota_var_label = tk.StringVar(value='包 0 / 0  |  已收 0 B')
        tk.Label(ota_body, textvariable=self.ota_var_label, bg=c['surface'],
                 fg=c['text_sub'], font=FONT_MONO).pack(anchor='w')

        ota_btns = tk.Frame(ota_body, bg=c['surface'])
        ota_btns.pack(fill='x', pady=(14, 0))
        ttk.Button(ota_btns, text='进入 BOOT', style='Primary.TButton',
                   command=self._enter_boot).pack(side='left', padx=(0, 6))
        ttk.Button(ota_btns, text='注入一次 NAK', command=self._inject_nak).pack(side='left', padx=(0, 6))
        ttk.Button(ota_btns, text='丢弃一次 ACK', command=self._drop_ack).pack(side='left')

        # (0, 1) 运行日志
        log_card, log_body = make_card(grid, '运行日志环形存储', '0x8A / 0xB4 ~ 0xB9', pad=(14, 12))
        log_card.grid(row=0, column=1, sticky='nsew', padx=(6, 0), pady=(0, 6))

        log_top = tk.Frame(log_body, bg=c['surface'])
        log_top.pack(fill='x')
        self.log_lock_badge = make_badge(log_top, '已锁定', c['warning_soft'], c['warning_text'])
        self.log_lock_badge.pack(side='left')
        self.log_var = tk.StringVar(value='0 / 1113 槽')
        tk.Label(log_top, textvariable=self.log_var, bg=c['surface'],
                 fg=c['text_sub'], font=FONT_MONO_BOLD).pack(side='right')

        self.log_bar = ttk.Progressbar(log_body, maximum=100,
                                       style='Success.Horizontal.TProgressbar')
        self.log_bar.pack(fill='x', pady=(8, 12))

        log_btns = tk.Frame(log_body, bg=c['surface'])
        log_btns.pack(fill='x')
        log_btns.columnconfigure(0, weight=1, uniform='lb')
        log_btns.columnconfigure(1, weight=1, uniform='lb')
        ttk.Button(log_btns, text='追加周期记录',
                   command=lambda: self._append_log(0x5A)).grid(row=0, column=0, sticky='ew', padx=(0, 4), pady=(0, 6))
        ttk.Button(log_btns, text='追加故障记录',
                   command=lambda: self._append_log(0xA5)).grid(row=0, column=1, sticky='ew', padx=(4, 0), pady=(0, 6))
        ttk.Button(log_btns, text='注入 CRC 坏槽',
                   command=self._bad_slot).grid(row=1, column=0, sticky='ew', padx=(0, 4))
        ttk.Button(log_btns, text='重置日志', style='SoftDanger.TButton',
                   command=self._reset_log).grid(row=1, column=1, sticky='ew', padx=(4, 0))

        # (1, 0) 系统健康监控
        hlth_card, hlth_body = make_card(grid, '系统健康监控', '0xD4 / 0xD5', pad=(14, 12))
        hlth_card.grid(row=1, column=0, sticky='nsew', padx=(0, 6), pady=(6, 0))

        hlth_top = tk.Frame(hlth_body, bg=c['surface'])
        hlth_top.pack(fill='x')
        self.health_badge = make_badge(hlth_top, '健康正常', c['success_soft'], c['success_text'])
        self.health_badge.pack(side='left')
        self.health_var = tk.StringVar(value='告警 0x0000  |  锁存 0x0000')
        tk.Label(hlth_top, textvariable=self.health_var, bg=c['surface'],
                 fg=c['text_sub'], font=FONT_MONO).pack(side='right')

        hb = tk.Frame(hlth_body, bg=c['surface'])
        hb.pack(fill='x', pady=(14, 0))
        hb.columnconfigure(0, weight=1, uniform='hb')
        hb.columnconfigure(1, weight=1, uniform='hb')
        for idx, (text, mask) in enumerate((('栈危急 (0x02)', 0x02), ('堆预警 (0x04)', 0x04),
                                            ('CPU 过载 (0x10)', 0x10), ('队列满 (0x20)', 0x20))):
            ttk.Button(hb, text=text,
                       command=lambda m=mask: self.engine.set_health_alarm(m)).grid(
                row=idx // 2, column=idx % 2, sticky='ew',
                padx=(0, 4) if idx % 2 == 0 else (4, 0), pady=(0, 6))
        ttk.Button(hb, text='清除告警与锁存', style='SoftDanger.TButton',
                   command=self._clear_latch).grid(row=2, column=0, columnspan=2, sticky='ew', pady=(2, 0))

        # (1, 1) BMS 高级调试 & 0xEE 绘图
        bms_card, bms_body = make_card(grid, 'BMS 高级调试与绘图推送', '0xD0 / 0xD2 / 0xD6 / 0xEE', pad=(14, 12))
        bms_card.grid(row=1, column=1, sticky='nsew', padx=(6, 0), pady=(6, 0))

        self.bms_scope_badge = make_badge(bms_body, '提示：部分项仅 BMS V3 / MPPT V1 生效',
                                          c['neutral_soft'], c['neutral_text'])
        self.bms_scope_badge.pack(anchor='w', pady=(0, 6))

        self.bms_var = tk.StringVar(value='-')
        tk.Label(bms_body, textvariable=self.bms_var, bg=c['surface'],
                 fg=c['text_sub'], font=FONT_MONO).pack(anchor='w', pady=(0, 10))

        bg_grid = tk.Frame(bms_body, bg=c['surface'])
        bg_grid.pack(fill='x')
        for col in range(3):
            bg_grid.columnconfigure(col, weight=1, uniform='bg')

        bms_actions = [
            ('进入标定', self._enter_calib),
            ('中止标定', self._abort_calib),
            ('均衡快照', self._bal_status),
            ('强制关均衡', self._bal_off),
            ('SOX 默认流', self._sox_default),
            ('SOX 全关', self._sox_off),
        ]
        for idx, (label, cmd) in enumerate(bms_actions):
            ttk.Button(bg_grid, text=label, command=cmd).grid(
                row=idx // 3, column=idx % 3, sticky='ew',
                padx=(0 if idx % 3 == 0 else 3, 0 if idx % 3 == 2 else 3),
                pady=(0, 6))
        ttk.Button(bg_grid, text='触发推送一次 0xEE 绘图帧', style='Primary.TButton',
                   command=self._push_plot).grid(row=2, column=0, columnspan=3, sticky='ew', pady=(2, 0))

    # ==================================================================
    # 底部状态栏
    # ==================================================================
    def _build_status_bar(self):
        c = COLORS
        tk.Frame(self.root, bg=c['border_soft'], height=1).pack(fill='x')
        bar = tk.Frame(self.root, bg=c['surface'], height=28)
        bar.pack(fill='x')
        bar.pack_propagate(False)

        self.support_badge = make_badge(bar, '已实现', c['success_soft'], c['success_text'], padx=6, pady=1)
        self.support_badge.pack(side='left', padx=(10, 8), pady=4)

        self.status_var = tk.StringVar()
        tk.Label(bar, textvariable=self.status_var, bg=c['surface'], fg=c['text_sub'],
                 font=FONT_SMALL).pack(side='left', pady=4)

        self.uptime_var = tk.StringVar(value='运行 00:00:00')
        tk.Label(bar, textvariable=self.uptime_var, bg=c['surface'], fg=c['text_muted'],
                 font=FONT_SMALL).pack(side='right', padx=(0, 12), pady=4)

        self.resync_var = tk.StringVar(value='缓冲复位 0 次')
        tk.Label(bar, textvariable=self.resync_var, bg=c['surface'], fg=c['text_muted'],
                 font=FONT_SMALL).pack(side='right', padx=(0, 14), pady=4)

    # ==================================================================
    # 传输层控制
    # ==================================================================
    @staticmethod
    def _ports():
        try:
            from serial.tools import list_ports
            return [p.device for p in list_ports.comports()] or ['COM1']
        except Exception:
            try:
                import winreg
                ports = []
                with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                                    r'HARDWARE\DEVICEMAP\SERIALCOMM') as key:
                    i = 0
                    while True:
                        try:
                            _, v, _ = winreg.EnumValue(key, i)
                            ports.append(str(v))
                            i += 1
                        except OSError:
                            break
                return sorted(ports) or ['COM1']
            except Exception:
                return ['COM1']

    def _refresh_ports(self):
        if self.transport_var.get() == 'serial':
            self.port_box['values'] = self._ports()

    def _on_transport_changed(self):
        if self.transport is not None:
            self._close_link()
        mode = self.transport_var.get()

        # 先隐藏按需显示的控件，避免非串口模式下顶栏拥挤
        self.refresh_btn.pack_forget()
        self.baud_label.pack_forget()
        self.baud_box.pack_forget()

        if mode == 'serial':
            self.port_label.configure(text='串口')
            ports = self._ports()
            self.port_box.configure(width=10, state='normal', values=ports)
            if not self.port_var.get() or ':' in self.port_var.get() or '自动' in self.port_var.get():
                self.port_var.set(ports[0] if ports else 'COM1')
            self.refresh_btn.pack(side='left', padx=(0, 6), before=self.conn_btn)
            self.baud_label.pack(side='left', padx=(2, 4), before=self.conn_btn)
            self.baud_box.pack(side='left', padx=(0, 4), before=self.conn_btn)
            self.conn_btn.configure(text='打开串口', style='Primary.TButton')
        elif mode == 'tcp':
            self.port_label.configure(text='监听地址')
            self.port_box.configure(width=16, state='normal', values=['127.0.0.1:7000'])
            if ':' not in self.port_var.get():
                self.port_var.set('127.0.0.1:7000')
            self.conn_btn.configure(text='启动 TCP', style='Primary.TButton')
        elif mode == 'virtual':
            self.port_label.configure(text='虚拟串口')
            self.port_box.configure(width=18, state='disabled', values=[])
            self._refresh_virtual_hint()
            self.conn_btn.configure(text='启动虚拟串口', style='Primary.TButton')
        else:
            self.port_label.configure(text='演示脚本')
            self.port_box.configure(width=12, state='disabled', values=[])
            self.port_var.set('内置请求序列')
            self.conn_btn.configure(text='开始演示', style='Primary.TButton')

    def _refresh_virtual_hint(self):
        from ..usbip_serial import is_usbip_driver_ready
        from ..virtual_serial import driver_running
        if is_usbip_driver_ready():
            self.port_var.set('usbip-win2 就绪（单口直连）')
        elif driver_running():
            self.port_var.set('com0com 就绪（自动端口对）')
            self.baud_label.pack(side='left', padx=(4, 4), before=self.conn_btn)
            self.baud_box.pack(side='left', padx=(0, 4), before=self.conn_btn)
        else:
            self.port_var.set('需先安装 usbip-win2 驱动')

    def _start_lab(self):
        self.transport_var.set('tcp')
        self._on_transport_changed()
        self.port_var.set('127.0.0.1:0')
        self._toggle_link()
        if self.transport is None:
            return
        self._append_log_record('SYS', '', '实验台已启动',
                                f'TCP 127.0.0.1:{self.transport.port}，上位机已连接')

    def _auto_start_tcp(self):
        if self.transport_var.get() == 'tcp' and self.transport is None:
            self._toggle_link()

    def _toggle_link(self):
        if self.transport is not None:
            self._close_link()
            return
        mode = self.transport_var.get()
        try:
            if mode == 'tcp':
                host, port = parse_endpoint(self.port_var.get())
                self.transport = TcpTransport(host, port, on_event=self._on_transport_event)
                self.port_var.set(f'{host}:{self.transport.port}')
                opened = f'TCP 监听 {host}:{self.transport.port}'
                badge_text = f'● TCP {host}:{self.transport.port}'
            elif mode == 'demo':
                self.transport = DemoTransport(self.profile, on_event=self._on_transport_event)
                opened = f'演示模式（{len(self.transport.frames)} 帧）'
                badge_text = '● 演示模式运行中'
            elif mode == 'virtual':
                from ..usbip_serial import (
                    UsbipSerialTransport, find_bundled_usbip_installer,
                    install_bundled_usbip, is_usbip_driver_ready,
                )
                from ..virtual_serial import driver_running, ensure_pair
                if is_usbip_driver_ready():
                    self.transport = UsbipSerialTransport(on_event=self._on_transport_event)
                    com = self.transport.com_port
                    self.port_var.set(f'{com}（上位机直连）')
                    opened = f'虚拟 USB 串口 {com}（上位机请直接打开 {com}）'
                    badge_text = f'● 虚拟串口 {com}'
                elif driver_running():
                    pair = ensure_pair()
                    self.transport = SerialTransport(pair.sim_port, int(self.baud_var.get()))
                    opened = f'虚拟串口 {pair.sim_port}（上位机请打开 {pair.host_port}）'
                    badge_text = f'● 虚拟串口 {pair.sim_port} ↔ {pair.host_port}'
                else:
                    installer = find_bundled_usbip_installer()
                    if installer is not None and messagebox.askyesno(
                        '安装 Win11 虚拟串口驱动',
                        '未检测到运行中的 usbip-win2 虚拟串口驱动。\n\n'
                        '本软件已内置微软签名的 usbip-win2 官方安装包'
                        '（免关安全启动、免开测试模式）。\n'
                        '是否立即启动安装？\n\n'
                        '提示：安装需管理员权限，期间 USB 设备会短暂重连 1~2 秒；'
                        '安装完成后再次点击“启动虚拟串口”即可使用。',
                    ):
                        install_bundled_usbip()
                        self._append_log_record('SYS', '', '驱动安装',
                                                f'已启动 {installer.name}，安装完成后请再次点击“启动虚拟串口”')
                    elif installer is None:
                        messagebox.showerror(
                            '未安装驱动',
                            '未检测到 usbip-win2 驱动，且 tools/usbip-win2/ 下未找到安装包。',
                        )
                    return
            else:
                self.transport = SerialTransport(self.port_var.get(), int(self.baud_var.get()))
                opened = f'串口 {self.port_var.get()} @ {self.baud_var.get()}'
                badge_text = f'● 串口 {self.port_var.get()}'
        except (RuntimeError, OSError, ValueError) as exc:
            self.transport = None
            messagebox.showerror('打开失败', str(exc))
            return

        self.reader_stop.clear()
        self.reader_thread = threading.Thread(target=self._reader_loop, daemon=True)
        self.reader_thread.start()
        self.conn_btn.configure(text='断开连接', style='Danger.TButton')
        self.link_badge.configure(text=badge_text, bg='#064E3B', fg='#6EE7B7')
        self._append_log_record('SYS', '', '传输已打开', opened)
        if self.lab_mode and mode == 'tcp' and self.host_tester is not None:
            self.host_tester.connect('127.0.0.1', self.transport.port)

    def _on_transport_event(self, msg: str):
        self._on_log('SYS', '', '传输事件', msg)

    def _close_link(self):
        self.reader_stop.set()
        if self.reader_thread:
            self.reader_thread.join(timeout=1.0)
        with self.transport_lock:
            if self.transport is not None:
                self.transport.close()
                self.transport = None
        if self.lab_mode and self.host_tester is not None:
            self.host_tester.disconnect()
        btn_label = {'serial': '打开串口', 'tcp': '启动 TCP',
                     'demo': '开始演示', 'virtual': '启动虚拟串口'}.get(self.transport_var.get(), '打开')
        self.conn_btn.configure(text=btn_label, style='Primary.TButton')
        self.link_badge.configure(text='○ 未连接', bg='#1E293B', fg='#94A3B8')
        if self.transport_var.get() == 'virtual':
            self._refresh_virtual_hint()
        self._append_log_record('SYS', '', '传输已关闭', '')

    def _reader_loop(self):
        while not self.reader_stop.is_set():
            transport = self.transport
            if transport is None:
                break
            try:
                data = transport.read(256)
            except Exception as exc:
                self._on_transport_event(f'读取失败：{exc}')
                break
            if data:
                self._write(self.engine.process_incoming_bytes(data))
            self._write(self.engine.poll_async_packets())
            with self.engine.lock:
                self.device.tick()
            time.sleep(0.005)

    def _write(self, packets):
        if not packets or self.transport is None:
            return
        with self.transport_lock:
            if self.transport is None:
                return
            for pkt in packets:
                try:
                    self.transport.write(pkt)
                except Exception:
                    return

    # ==================================================================
    # 独立弹出上位机测试窗口（非 --lab 模式快捷入口）
    # ==================================================================
    def _open_host_popup(self):
        if self._host_popup is not None and self._host_popup.winfo_exists():
            self._host_popup.lift()
            return
        win = tk.Toplevel(self.root)
        win.title('百酷上位机测试器')
        win.geometry('840x580')
        win.minsize(700, 460)
        win.configure(bg=COLORS['bg'])

        frame = HostTesterFrame(win, profile_getter=lambda: self.profile, embedded=False)
        frame.pack(fill='both', expand=True)
        if isinstance(self.transport, TcpTransport):
            frame.set_endpoint(self.transport.host, self.transport.port)

        def _close():
            frame.close()
            win.destroy()
            self._host_popup = None
            self._host_popup_frame = None

        win.protocol('WM_DELETE_WINDOW', _close)
        self._host_popup = win
        self._host_popup_frame = frame

    # ==================================================================
    # 报文日志系统（带环形缓存、历史过滤、搜索、暗色着色、暂停滚动）
    # ==================================================================
    def _on_log(self, direction, raw_hex, name, summary):
        self.log_queue.put((direction, raw_hex, name, summary))

    def _drain_logs(self):
        batch = []
        while True:
            try:
                batch.append(self.log_queue.get_nowait())
            except queue.Empty:
                break
        if batch:
            for direction, raw_hex, name, summary in batch:
                if direction == 'RX':
                    self.rx_count += 1
                elif direction == 'TX':
                    self.tx_count += 1
                elif direction == 'PUSH':
                    self.push_count += 1
                self._append_log_record(direction, raw_hex, name, summary)
            self._update_log_counters()
        self._drain_after = self.root.after(60, self._drain_logs)

    def _update_log_counters(self):
        self.rx_pill.configure(text=f'RX {self.rx_count}')
        self.tx_pill.configure(text=f'TX {self.tx_count}')
        self.push_pill.configure(text=f'PUSH {self.push_count}')

    def _matches_log_filter(self, rec) -> bool:
        _ts, direction, raw_hex, name, summary = rec
        if self.direction_filter != '全部' and direction != self.direction_filter:
            return False
        kw = self.log_search_var.get().strip().lower()
        if kw:
            hay = f'{direction} {name} {summary} {raw_hex}'.lower()
            if kw not in hay:
                return False
        return True

    def _append_log_record(self, direction, raw_hex, name, summary):
        rec = (time.strftime('%H:%M:%S'), direction, raw_hex, name, summary)
        self.log_records.append(rec)
        if not self._matches_log_filter(rec):
            return
        self._insert_log_widget(rec)
        if not self.pause_var.get():
            self.log_text.see('end')

    def _insert_log_widget(self, rec):
        ts, direction, raw_hex, name, summary = rec
        w = self.log_text
        w.configure(state='normal')
        w.insert('end', f'[{ts}] ', 'ts')
        tag = direction if direction in ('RX', 'TX', 'PUSH', 'SYS', 'ERR') else 'SYS'
        w.insert('end', f'{direction:<4} ', tag)
        w.insert('end', pad_display(name, 26), 'cmd')
        if summary:
            w.insert('end', summary, 'summary')
        w.insert('end', '\n')
        if raw_hex and self.show_hex_var.get():
            w.insert('end', f'           {raw_hex}\n', 'hex')
        if int(w.index('end-1c').split('.')[0]) > 4000:
            w.delete('1.0', '400.0')
        w.configure(state='disabled')

    def _on_log_filter_changed(self):
        self.direction_filter = self.dir_var.get()
        self._rebuild_log_view()

    def _on_pause_toggled(self):
        if not self.pause_var.get():
            self.log_text.see('end')

    def _rebuild_log_view(self):
        w = self.log_text
        w.configure(state='normal')
        w.delete('1.0', 'end')
        for rec in self.log_records:
            if not self._matches_log_filter(rec):
                continue
            ts, direction, raw_hex, name, summary = rec
            w.insert('end', f'[{ts}] ', 'ts')
            tag = direction if direction in ('RX', 'TX', 'PUSH', 'SYS', 'ERR') else 'SYS'
            w.insert('end', f'{direction:<4} ', tag)
            w.insert('end', pad_display(name, 26), 'cmd')
            if summary:
                w.insert('end', summary, 'summary')
            w.insert('end', '\n')
            if raw_hex and self.show_hex_var.get():
                w.insert('end', f'           {raw_hex}\n', 'hex')
        w.configure(state='disabled')
        if not self.pause_var.get():
            w.see('end')

    def _clear_log(self):
        self.log_records.clear()
        self.rx_count = 0
        self.tx_count = 0
        self.push_count = 0
        self._update_log_counters()
        self.log_text.configure(state='normal')
        self.log_text.delete('1.0', 'end')
        self.log_text.configure(state='disabled')

    def _export_log(self):
        path = filedialog.asksaveasfilename(defaultextension='.log',
                                            filetypes=[('日志文件', '*.log'), ('文本', '*.txt')])
        if path:
            with open(path, 'w', encoding='utf-8') as fh:
                fh.write(self.log_text.get('1.0', 'end'))

    # ==================================================================
    # Profile 配置联动
    # ==================================================================
    def _refresh_versions(self):
        versions = VERSION_CHOICES.get(self.device_var.get(), [])
        self.version_box['values'] = versions
        if versions:
            self.version_var.set(versions[0])
            self._refresh_role_link()
            self._apply_profile()

    def _on_version_changed(self):
        self._refresh_role_link()
        self._apply_profile()

    def _on_role_changed(self):
        self._refresh_role_link()
        self._apply_profile()

    def _refresh_role_link(self):
        is_bms = self.device_var.get() == DEVICE_BMS
        version = self.version_var.get()
        roles = ([ROLE_MASTER, ROLE_SLAVE] if is_bms and version in ('v1', 'v2')
                 else [ROLE_MASTER])
        self.role_box['values'] = roles
        if self.role_var.get() not in roles:
            self.role_var.set(roles[0])
        links = ([LINK_EXTERNAL] if self.role_var.get() == ROLE_SLAVE or not is_bms
                 else [LINK_EXTERNAL, LINK_INTERNAL])
        self.link_box['values'] = links
        if self.link_var.get() not in links:
            self.link_var.set(links[0])
        self.role_box.configure(state='readonly' if len(roles) > 1 else 'disabled')
        self.link_box.configure(state='readonly' if len(links) > 1 else 'disabled')

    def _apply_profile(self):
        profile = build_profile(self.device_var.get(), self.version_var.get(),
                                role=self.role_var.get(), link=self.link_var.get(),
                                ota_ver=self.ota_var.get(),
                                emulate_quirks=self.quirks_var.get())
        self.engine.set_profile(profile)
        self.profile = profile
        self._inspect_sig = None
        self._refresh_profile_status()
        self._rebuild_device_panels()
        self._update_switch_buttons()
        self._refresh_mem()
        if self.host_tester is not None:
            self.host_tester.set_profile(profile)
        if self.transport is not None and self.transport_var.get() == 'demo':
            self._close_link()
            self._toggle_link()

    def _refresh_profile_status(self):
        c = COLORS
        if self.engine.supported:
            self.support_badge.configure(text='已实现', bg=c['success_soft'], fg=c['success_text'])
        else:
            self.support_badge.configure(text='未实现', bg=c['danger_soft'], fg=c['danger_text'])
        self.status_var.set(self.profile.describe())

        if self.profile.device == DEVICE_BMS and self.profile.version == 'v3':
            self.bms_scope_badge.configure(text='当前 BMS V3：全部调试项可用',
                                           bg=c['success_soft'], fg=c['success_text'])
        elif self.profile.device == DEVICE_MPPT:
            self.bms_scope_badge.configure(text='当前 MPPT V1：支持 0xEE 绘图帧推送',
                                           bg=c['primary_soft'], fg=c['primary'])
        else:
            self.bms_scope_badge.configure(text='提示：以下调试项主要面向 BMS V3 / MPPT V1',
                                           bg=c['neutral_soft'], fg=c['neutral_text'])

    # ==================================================================
    # 左侧控制操作（按设备角色动态适配）
    # ==================================================================
    def _rebuild_device_panels(self):
        dev = self.profile.device
        if dev != self._switch_device:
            for child in self.sw_body.winfo_children():
                child.destroy()
            self.switch_btns.clear()
            items = SWITCHES_BY_DEVICE.get(dev, SWITCHES_BY_DEVICE[DEVICE_HOST])
            for i, (text, obj, _attr, _kind) in enumerate(items):
                btn = tk.Button(
                    self.sw_body, text=f'● {text}  开', anchor='w', padx=8, pady=4,
                    relief='flat', bd=0, cursor='hand2', font=FONT_UI,
                    highlightthickness=1,
                    command=lambda o=obj: self._toggle_switch(o),
                )
                btn.grid(row=i // 2, column=i % 2, sticky='ew',
                         padx=(0, 4) if i % 2 == 0 else (4, 0),
                         pady=(0, 4) if i < len(items) - 2 else (0, 0))
                self.switch_btns[obj] = btn
            self._switch_device = dev

        if dev != self._extra_device:
            for child in self.device_extra_frame.winfo_children():
                child.destroy()
            c = COLORS
            if dev == DEVICE_BMS:
                row = tk.Frame(self.device_extra_frame, bg=c['surface'])
                row.pack(fill='x')
                for idx, (label, fn) in enumerate((
                    ('电流归零(0A)', self._bms_zero_curr),
                    ('单体齐平', self._bms_flat_cells),
                    ('压差 120mV', self._bms_spread_cells),
                )):
                    row.columnconfigure(idx, weight=1, uniform='be')
                    ttk.Button(row, text=label, style='Chip.TButton',
                               command=fn).grid(row=0, column=idx, sticky='ew',
                                                padx=(0 if idx == 0 else 3, 0 if idx == 2 else 3))
            elif dev == DEVICE_MPPT:
                row = tk.Frame(self.device_extra_frame, bg=c['surface'])
                row.pack(fill='x')
                tk.Label(row, text='PV(V)', bg=c['surface'], fg=c['text_sub'],
                         font=FONT_SMALL).pack(side='left')
                self.pv_volt_var = tk.StringVar(value=f'{self.device.pv_volt / 10:.1f}')
                pv_sp = ttk.Spinbox(row, from_=0, to=150, increment=5, width=6,
                                    textvariable=self.pv_volt_var, command=self._on_mppt_inputs)
                pv_sp.pack(side='left', padx=(4, 10))
                pv_sp.bind('<Return>', lambda _e: self._on_mppt_inputs())
                pv_sp.bind('<FocusOut>', lambda _e: self._on_mppt_inputs())

                tk.Label(row, text='充功(W)', bg=c['surface'], fg=c['text_sub'],
                         font=FONT_SMALL).pack(side='left')
                self.mppt_pwr_var = tk.StringVar(value=str(self.device.mppt_chg_pwr_set))
                pw_sp = ttk.Spinbox(row, from_=0, to=800, increment=50, width=6,
                                    textvariable=self.mppt_pwr_var, command=self._on_mppt_inputs)
                pw_sp.pack(side='left', padx=(4, 0))
                pw_sp.bind('<Return>', lambda _e: self._on_mppt_inputs())
                pw_sp.bind('<FocusOut>', lambda _e: self._on_mppt_inputs())
            self._extra_device = dev

    def _on_auto_tick(self):
        with self.engine.lock:
            self.device.auto_tick_enabled = bool(self.auto_tick_var.get())

    def _bms_zero_curr(self):
        with self.engine.lock:
            self.device.auto_tick_enabled = False
            self.device.bat_curr = 0
        self.auto_tick_var.set(False)

    def _bms_flat_cells(self):
        with self.engine.lock:
            self.device.distribute_total_to_cells(5120, spread_mv=0)
            self.device._cell_ripple = [0] * len(self.device.cell_volts_mv)

    def _bms_spread_cells(self):
        with self.engine.lock:
            self.device.distribute_total_to_cells(5120, spread_mv=60)
            self.device._cell_ripple = [0] * len(self.device.cell_volts_mv)

    def _on_mppt_inputs(self):
        try:
            pv_v = max(0.0, min(150.0, float(self.pv_volt_var.get())))
            pwr = max(0, min(800, int(float(self.mppt_pwr_var.get()))))
        except (ValueError, tk.TclError):
            return
        with self.engine.lock:
            self.device.pv_volt = int(round(pv_v * 10))
            self.device._pv_volt_ripple = 0
            self.device.mppt_chg_pwr_set = pwr

    def _apply_scenario(self, key):
        with self.engine.lock:
            self.device.apply_preset_scenario(key)
        self.active_scenario = key
        for k, btn in self.scenario_btns.items():
            btn.configure(style='ActiveChip.TButton' if k == key else 'Chip.TButton')
        self.soc_var.set(self.device.soc)
        self.soc_readout.configure(text=f'{self.device.soc}%')
        self._update_switch_buttons()

    def _on_soc(self):
        val = int(self.soc_var.get())
        with self.engine.lock:
            self.device.soc = val
        self.soc_readout.configure(text=f'{val}%')

    def _on_slaves(self):
        try:
            num = max(1, min(16, int(self.slave_var.get())))
        except (ValueError, tk.TclError):
            num = self.device.para_online_num
        self.slave_var.set(num)
        with self.engine.lock:
            self.device.set_para_online(num)
        self.para_hint.configure(text=f'1 主 {num - 1} 从')

    def _toggle_switch(self, obj):
        with self.engine.lock:
            if obj == -1:
                self.profile.mppt_plot_enabled = not self.profile.mppt_plot_enabled
            else:
                self.device.handle_switch_command(obj, 0xFF)
        self._update_switch_buttons()

    def _update_switch_buttons(self):
        c = COLORS
        d = self.device
        items = SWITCHES_BY_DEVICE.get(self.profile.device, SWITCHES_BY_DEVICE[DEVICE_HOST])
        for label, obj, attr, kind in items:
            btn = self.switch_btns.get(obj)
            if btn is None:
                continue
            if kind == 'plot':
                is_on = bool(self.profile.mppt_plot_enabled)
                is_err = False
            elif kind == 'bool':
                is_on = bool(getattr(d, attr))
                is_err = False
            elif kind == 'dev':
                val = getattr(d, attr)
                is_on = val == DevState.WORK
                is_err = val == DevState.ERR
            else:
                val = getattr(d, attr)
                is_on = val == InOutState.WORK
                is_err = val == InOutState.ERR
            if is_err:
                btn.configure(text=f'▲ {label}  故障', bg=c['danger_soft'], fg=c['danger_text'],
                              activebackground='#FECACA', highlightbackground='#FCA5A5')
            elif is_on:
                btn.configure(text=f'● {label}  开', bg=c['success_soft'], fg=c['success_text'],
                              activebackground='#A7F3D0', highlightbackground='#6EE7B7')
            else:
                btn.configure(text=f'○ {label}  关', bg=c['surface_alt'], fg=c['text_muted'],
                              activebackground=c['border_soft'], highlightbackground=c['border_soft'])

    def _on_fault_toggle(self, key: str, var: tk.BooleanVar):
        self.engine.inject_fault(key, var.get())
        self._update_switch_buttons()

    def _clear_faults(self):
        for var in self.fault_vars.values():
            var.set(False)
        self.engine.inject_fault('clear_all', True)
        self._update_switch_buttons()

    # ==================================================================
    # 500ms 周期面板刷新
    # ==================================================================
    def _tick_panels(self):
        c = COLORS
        d = self.device
        if self.transport is None:
            d.tick()
        in_pwr, out_pwr, _ = d.get_net_power()

        self.ov_labels['volt'].configure(text=f'{d.bat_volt / 100:.2f} V')
        curr_a = d.bat_curr / 100
        curr_color = c['success'] if curr_a > 0.5 else (c['warning'] if curr_a < -0.5 else c['text'])
        self.ov_labels['curr'].configure(text=f'{curr_a:+.2f} A', fg=curr_color)
        self.ov_labels['pin'].configure(text=f'{in_pwr} W')
        self.ov_labels['pout'].configure(text=f'{out_pwr} W')

        # SOC 颜色分级
        soc_style = ('Success.Horizontal.TProgressbar' if d.soc >= 50
                     else 'Warning.Horizontal.TProgressbar' if d.soc >= 20
                     else 'Danger.Horizontal.TProgressbar')
        soc_fg = c['success'] if d.soc >= 50 else (c['warning'] if d.soc >= 20 else c['danger'])
        self.ov_labels['soc'].configure(text=f'{d.soc} %', fg=soc_fg)
        self.soc_bar.configure(value=d.soc, style=soc_style)

        # 系统状态 & 功率流向徽标
        st_cn = DEV_STATE_CN.get(d.sys_state, str(d.sys_state))
        if d.sys_state == DevState.WORK:
            self.sys_state_badge.configure(text=st_cn, bg=c['primary_soft'], fg=c['primary'])
        elif d.sys_state == DevState.ERR:
            self.sys_state_badge.configure(text=st_cn, bg=c['danger_soft'], fg=c['danger_text'])
        elif d.sys_state == DevState.OTA:
            self.sys_state_badge.configure(text=st_cn, bg=c['warning_soft'], fg=c['warning_text'])
        else:
            self.sys_state_badge.configure(text=st_cn, bg=c['neutral_soft'], fg=c['neutral_text'])

        flow = d.get_flow_direction()
        if flow == 1:
            self.flow_badge.configure(text='⚡ 充电中', bg=c['success_soft'], fg=c['success_text'])
        elif flow == 2:
            self.flow_badge.configure(text='🔋 放电中', bg=c['warning_soft'], fg=c['warning_text'])
        else:
            self.flow_badge.configure(text='⏸ 待机', bg=c['neutral_soft'], fg=c['neutral_text'])

        # 顶部告警徽标
        alarms = d.get_active_alarm_count()
        if alarms:
            self.alarm_badge.configure(text=f'▲ {alarms} 项模块故障', bg='#7F1D1D', fg='#FCA5A5')
        else:
            self.alarm_badge.configure(text='✓ 系统正常', bg='#064E3B', fg='#6EE7B7')

        self._update_switch_buttons()

        # OTA 诊断（修复解包顺序：received_packs, total_packs, received_bytes）
        rx_packs, total_packs, rx_bytes = self.engine.ota.progress()
        pct = min(100.0, rx_packs / total_packs * 100.0) if total_packs else 0.0
        ota_st = self.engine.ota.state
        ota_bg, ota_fg = ((c['primary_soft'], c['primary']) if ota_st == 2
                          else (c['warning_soft'], c['warning_text']) if ota_st == 1
                          else (c['neutral_soft'], c['neutral_text']))
        self.ota_state_badge.configure(text=OTA_STATE_CN.get(ota_st, str(ota_st)), bg=ota_bg, fg=ota_fg)
        self.ota_pct_label.configure(text=f'{pct:.1f}%')
        self.ota_bar.configure(value=pct)
        self.ota_var_label.set(f'包 {rx_packs} / {total_packs}  |  已收 {rx_bytes} B')

        # 运行日志诊断
        used = self.engine.log.used_slots()
        cap = max(1, self.engine.log.slot_count)
        self.log_var.set(f'{used} / {cap} 槽')
        self.log_bar.configure(value=min(100.0, used / cap * 100.0))
        if self.engine.log.locked:
            self.log_lock_badge.configure(text='已锁定', bg=c['warning_soft'], fg=c['warning_text'])
        else:
            self.log_lock_badge.configure(text='已解锁', bg=c['success_soft'], fg=c['success_text'])

        # 健康监控诊断
        act_m = self.engine.health.active_mask
        lat_m = self.engine.health.latch_mask
        self.health_var.set(f'告警 0x{act_m:04X}  |  锁存 0x{lat_m:04X}')
        if act_m or lat_m:
            self.health_badge.configure(text='告警触发', bg=c['danger_soft'], fg=c['danger_text'])
        else:
            self.health_badge.configure(text='健康正常', bg=c['success_soft'], fg=c['success_text'])

        # BMS 高级诊断
        calib_cn = CALIB_STATE_CN.get(self.engine.calib.state, str(self.engine.calib.state))
        bal_cn = BAL_MODE_CN.get(self.engine.balance.ctrl_mode, str(self.engine.balance.ctrl_mode))
        self.bms_var.set(f'SOX 掩码 0x{self.engine.sox.mask:04X}  |  标定: {calib_cn}  |  均衡: {bal_cn}')

        # 底部状态栏实时更新
        self.resync_var.set(f'缓冲复位 {self.engine.decoder.resync_count} 次')
        secs = d.uptime_ms // 1000
        self.uptime_var.set(f'运行 {secs // 3600:02d}:{(secs % 3600) // 60:02d}:{secs % 60:02d}')

        self._refresh_inspect()
        self._tick_after = self.root.after(500, self._tick_panels)

    # ==================================================================
    # 实时数据检视（就地更新，不重置滚动与折叠状态）
    # ==================================================================
    def _force_rebuild_inspect(self):
        self._inspect_sig = None
        self._refresh_inspect()

    def _toggle_inspect_groups(self, opened: bool):
        for iid in self.inspect_tree.get_children():
            self.inspect_tree.item(iid, open=opened)

    def _inspect_groups_for_profile(self):
        d = self.device
        all_groups = [
            ('系统', {DEVICE_HOST, DEVICE_BMS, DEVICE_MPPT}, [
                ('系统状态', f'{DEV_STATE_CN.get(d.sys_state, d.sys_state)} ({d.sys_state})', '0x14[1]'),
                ('充放电许可', f'充 {d.chg_perm} / 放 {d.dsg_perm}', '0x14[4]'),
                ('State_T', f'0x{d.state_t:04X}', '0x0A[34~35]'),
                ('系统错误码', f'0x{d.sys_err_code:04X}', '0x14[2~3]'),
                ('初始化完成', f'0x{d.init_finish:04X}', '0x14[5~6]'),
                ('供电类型', str(d.sys_power_type), '0x14[7]'),
            ]),
            ('电池', {DEVICE_HOST, DEVICE_BMS, DEVICE_MPPT}, [
                ('总压', f'{d.bat_volt / 100:.2f} V', '0x08[2~3]'),
                ('总流', f'{d.bat_curr / 100:+.2f} A', '0x08[4~5]'),
                ('SOC', f'{d.soc} %', '0x08[14]'),
                ('最高 / 最低单体', f'{d.cell_max_mv} / {d.cell_min_mv} mV（差 {d.cell_max_mv - d.cell_min_mv} mV）', '0x1E'),
                ('最高 / 最低温度', f'{d.bat_temp_max} / {d.bat_temp_min} ℃', '0x0A[16~19]'),
                ('Host 汇总错误', f'0x{d.bms_host_err_u32:08X}', '0x0A[2~5]'),
                ('BMS 外部错误', f'0x{d.bms_ext_err_u32:08X}', 'BmsErrCode_N'),
                ('在线并机', f'{d.para_online_num} 台', '0x0A[32]'),
            ]),
            ('DCAC 逆变', {DEVICE_HOST}, [
                ('设备状态', f'{DEV_STATE_CN.get(d.dcac_state, d.dcac_state)} ({d.dcac_state})', '0x0C[1]'),
                ('充电状态', f'{IO_STATE_CN.get(d.dcac_chg_state, d.dcac_chg_state)} ({d.dcac_chg_state})', '0x0C[6]'),
                ('放电状态', f'{IO_STATE_CN.get(d.dcac_dischg_state, d.dcac_dischg_state)} ({d.dcac_dischg_state})', '0x0C[7]'),
                ('AC 输入', f'{d.ac_in_volt / 10:.1f} V / {d.ac_in_pwr} W', '0x0C[16~21]'),
                ('AC 输出', f'{d.ac_out_volt / 10:.1f} V / {d.ac_out_pwr} W', '0x0C[26~31]'),
                ('错误码', f'0x{d.dcac_err_u32:08X}', '0x0C[2~5]'),
            ]),
            ('MPPT 支路', {DEVICE_HOST, DEVICE_BMS}, [
                ('设备状态', f'{DEV_STATE_CN.get(d.mppt_state, d.mppt_state)} ({d.mppt_state})', '0x0E[1]'),
                ('工作模式', str(d.mppt_work_mode), '0x0E[2]'),
                ('PV 输入', f'{d.pv_volt / 10:.1f} V / {d.pv_curr / 100:.2f} A', '0x0E[19~22]'),
                ('输出功率', f'{d.pv_pwr / 10:.1f} W', '0x0E[29~30]'),
                ('错误码', f'0x{d.mppt_err_u32:08X}', '0x0E[3~6]'),
            ]),
            ('USB / DC 输出', {DEVICE_HOST}, [
                ('USB 输入', f'{d.usb_in_volt / 10:.1f} V / {d.usb_in_curr / 10:.1f} A', '0x10'),
                ('USB 输出', f'{d.usb_total_pwr} W', '0x10'),
                ('USB 错误', f'0x{d.usb_err_u16:04X}', '0x10[2~3]'),
                ('DC 输出', f'{d.dc_out_volt / 10:.1f} V / {d.dc_total_pwr} W', '0x12'),
                ('DC 错误', f'0x{d.dc_err_u8:02X}', '0x12[2]'),
            ]),
            ('BMS 高级（V3）', {DEVICE_BMS}, [
                ('AFE 状态', f'0x{d.afe_state:02X}', '0x1C[1]'),
                ('AFE 错误', f'0x{d.afe_err_u16:04X}', '0x1C[2~3]'),
                ('充 / 放 MOS', f'{IO_STATE_CN.get(d.chg_mos_state, d.chg_mos_state)} / {IO_STATE_CN.get(d.dsg_mos_state, d.dsg_mos_state)}', '0x1C[4~5]'),
                ('均衡状态', f'0x{d.bal_state:04X}', '0x1E[28~29]'),
                ('BMS 外部错误', f'0x{d.bms_ext_err_u32:08X}', '0x0A[2~5]'),
                ('并机状态 / 模式', f'{d.para_work_state} / {d.para_mode}', '0x18[2~3]'),
                ('循环次数', str(d.cycle_cnt), '0x0A[37~40]'),
                ('算法 SOC', f'{d.algo_soc_avg / 100:.2f} %', '0x0A[27~28]'),
            ]),
            ('MPPT 设备（V1）', {DEVICE_MPPT}, [
                ('设备状态', f'{DEV_STATE_CN.get(d.mppt_state, d.mppt_state)} ({d.mppt_state})', '0x08[1]'),
                ('工作状态', str(d.work_state), '0x08[2]'),
                ('PV 输入', f'{d.pv_volt / 10:.1f} V / {d.pv_curr / 100:.2f} A', '0x0E[1~4]'),
                ('MPPT 输出', f'{d.bat_volt / 100:.2f} V / {d.out_curr_centi_a / 100:.2f} A', '0x0E[7~10]'),
                ('PCB 温度', f'{d.pcb_temp} ℃', '0x0E[13~14]'),
                ('充电通道', str(d.chg_channel), '0x0A[1]'),
                ('充电功率设定', f'{d.mppt_chg_pwr_set} W', '0x40'),
                ('0xEE 推送次数', str(getattr(self.engine.handler, 'plot_count', 0)), '0xEE'),
            ]),
        ]
        if not self.only_relevant_var.get():
            return [(g, items) for g, _devs, items in all_groups]
        dev = self.profile.device
        return [(g, items) for g, devs, items in all_groups if dev in devs]

    def _refresh_inspect(self):
        rows = self._inspect_groups_for_profile()
        tree = self.inspect_tree
        sig = (self.profile.device, self.only_relevant_var.get(),
               tuple((g, len(items)) for g, items in rows))

        if sig != self._inspect_sig:
            tree.delete(*tree.get_children())
            for g_idx, (group, items) in enumerate(rows):
                g_iid = f'g{g_idx}'
                tree.insert('', 'end', iid=g_iid, text=group, open=True, tags=('group',))
                for r_idx, (name, value, offset) in enumerate(items):
                    tree.insert(g_iid, 'end', iid=f'g{g_idx}_{r_idx}', text=name,
                                values=(value, offset),
                                tags=('odd' if r_idx % 2 else 'even',))
            self._inspect_sig = sig
        else:
            for g_idx, (_group, items) in enumerate(rows):
                for r_idx, (_name, value, offset) in enumerate(items):
                    tree.item(f'g{g_idx}_{r_idx}', values=(value, offset))

        self.inspect_ts_label.configure(text=f'最近刷新 {time.strftime("%H:%M:%S")}')

    # ==================================================================
    # 记忆参数表与编辑弹窗
    # ==================================================================
    MEM_NAMES = {
        (0x00, 0x00): 'SYS / SysMemParam',
        (0x00, 0x01): 'SYS / 版本串',
        (0x00, 0x02): 'SYS / BootMemParam',
        (0x00, 0x03): 'SYS / AppVerAndParam',
        (0x01, 0x00): 'BMS / BmsMemParam',
        (0x01, 0x01): 'BMS / 版本串',
        (0x02, 0x00): 'DCAC / DcacMemParam',
        (0x02, 0x01): 'DCAC / VerInfo',
        (0x03, 0x00): 'MPPT / MpptMemParam',
        (0x04, 0x00): 'USB / UsbMemParam',
        (0x05, 0x00): 'Display / DispMemParam',
        (0x05, 0x01): 'Display / DispMemV2',
        (0x06, 0x00): 'AFE / AfeMemParam',
        (0x07, 0x00): 'SOX / SoxMemParam',
        (0x07, 0x01): 'ALGO / FastNV 或 AFE(V2)',
        (0x07, 0x02): 'ALGO / SlowNV 前段',
        (0x07, 0x03): 'ALGO / SlowNV 后段',
        (0x07, 0x04): 'ALGO / Status',
        (0x08, 0x00): 'PARA / ParaSlots',
    }

    def _mem_store_for(self, module: int):
        if module == 0x02 and self.profile.device == DEVICE_HOST:
            return self.engine.bms_mem
        return self.engine.mem

    def _refresh_mem(self):
        self.mem_cache = []
        with self.engine.lock:
            stores = [self.engine.mem]
            if self.profile.device == DEVICE_HOST:
                stores.append(self.engine.bms_mem)
            seen = set()
            for store in stores:
                for module, obj, item in store.keys():
                    if (module, obj, item) in seen:
                        continue
                    seen.add((module, obj, item))
                    data = store.read(module, obj, item) or b''
                    base = self.MEM_NAMES.get((obj, item), f'对象 0x{obj:02X} / 项目 0x{item:02X}')
                    suffix = ' (BMS透传)' if (module == 0x02 and self.profile.device == DEVICE_HOST) else ''
                    name = f'[M{module:02X}] {base}{suffix}'
                    writable = self._mem_writable(module, obj, item)
                    self.mem_cache.append((f'{module:02X}{obj:02X}{item:02X}', name, len(data),
                                           writable, data.hex(' ').upper()))
        self._render_mem_tree()

    def _render_mem_tree(self):
        tree = self.mem_tree
        tree.delete(*tree.get_children())
        kw = self.mem_search_var.get().strip().lower()
        shown = 0
        rw_cnt = 0
        for iid, name, length, writable, hex_str in self.mem_cache:
            if kw and kw not in name.lower() and kw not in hex_str.lower():
                continue
            rw_text = 'RW' if writable else 'RO'
            tag = ('rw_' if writable else 'ro_') + ('odd' if shown % 2 else 'even')
            tree.insert('', 'end', iid=iid, text=name, values=(length, rw_text, hex_str),
                        tags=(tag,))
            shown += 1
            if writable:
                rw_cnt += 1
        self.mem_count_label.configure(text=f'共 {shown} 项 · 可写 {rw_cnt} 项')

    def _mem_writable(self, module, obj, item):
        store = self._mem_store_for(module)
        it = store.items.get((module, obj, item))
        return bool(it and it.writable and it.length is not None)

    def _edit_mem(self):
        sel = self.mem_tree.selection()
        if not sel:
            return
        iid = sel[0]
        module, obj, item = int(iid[:2], 16), int(iid[2:4], 16), int(iid[4:], 16)
        if not self._mem_writable(module, obj, item):
            messagebox.showinfo('只读项', '该项为只读参数，写入将返回 0xFF')
            return

        store = self._mem_store_for(module)
        with self.engine.lock:
            it = store.items[(module, obj, item)]
            current = (store.read(module, obj, item) or b'').hex(' ').upper()
        c = COLORS

        dialog = tk.Toplevel(self.root)
        dialog.title('编辑记忆参数')
        dialog.transient(self.root)
        dialog.grab_set()
        dialog.configure(bg=c['bg'])
        dialog.resizable(True, False)

        card, body = make_card(
            dialog,
            f'[M{module:02X}] {self.MEM_NAMES.get((obj, item), f"0x{obj:02X}/0x{item:02X}")}',
            f'固定长度 {it.length} 字节',
            pad=(14, 12),
        )
        card.pack(fill='both', expand=True, padx=12, pady=12)

        text_box = tk.Text(body, width=66, height=4, font=FONT_MONO, wrap='word',
                           bg=c['surface_alt'], fg=c['text'], relief='flat',
                           highlightbackground=c['border'], highlightthickness=1, padx=8, pady=6)
        text_box.insert('1.0', current)
        text_box.pack(fill='x')
        text_box.focus_set()

        info_var = tk.StringVar(value=f'当前长度：{it.length} / {it.length} 字节')
        info_lbl = tk.Label(body, textvariable=info_var, bg=c['surface'], fg=c['text_sub'],
                            font=FONT_SMALL)
        info_lbl.pack(anchor='w', pady=(6, 0))

        def _check_len(_e=None):
            raw = text_box.get('1.0', 'end').replace(' ', '').replace('\n', '').strip()
            if len(raw) % 2 != 0:
                info_var.set('十六进制字符数需为偶数')
                info_lbl.configure(fg=c['danger'])
                return
            n = len(raw) // 2
            info_var.set(f'当前长度：{n} / {it.length} 字节')
            info_lbl.configure(fg=c['success'] if n == it.length else c['warning'])

        text_box.bind('<KeyRelease>', _check_len)

        def commit():
            raw = text_box.get('1.0', 'end').replace(' ', '').replace('\n', '').strip()
            try:
                data = bytes.fromhex(raw)
            except ValueError:
                messagebox.showerror('格式错误', '请输入合法的十六进制字符串', parent=dialog)
                return
            with self.engine.lock:
                err = store.write(module, obj, item, data)
            dialog.destroy()
            self._refresh_mem()
            messagebox.showinfo('写入结果', '写入成功' if err == 1 else f'写入失败（错误码 {err}）')

        btns = tk.Frame(body, bg=c['surface'])
        btns.pack(fill='x', pady=(12, 0))
        ttk.Button(btns, text='写入参数', style='Primary.TButton', command=commit).pack(side='right')
        ttk.Button(btns, text='取消', command=dialog.destroy).pack(side='right', padx=(0, 8))
        dialog.bind('<Escape>', lambda _e: dialog.destroy())

        dialog.update_idletasks()
        x = self.root.winfo_x() + (self.root.winfo_width() - dialog.winfo_width()) // 2
        y = self.root.winfo_y() + (self.root.winfo_height() - dialog.winfo_height()) // 2
        dialog.geometry(f'+{max(0, x)}+{max(0, y)}')

    # ==================================================================
    # 诊断动作
    # ==================================================================
    def _inject_nak(self):
        self.engine.ota.inject_nak_at_packet = max(1, self.engine.ota.received_packs + 1)
        self._append_log_record('SYS', '', 'OTA 故障注入',
                                f'将在第 {self.engine.ota.inject_nak_at_packet} 包注入一次 NAK')

    def _drop_ack(self):
        self.engine.ota.drop_ack_once = True
        self._append_log_record('SYS', '', 'OTA 故障注入', '已设置丢弃下一次 0xC6 ACK')

    def _enter_boot(self):
        self.engine.ota.enter_boot()
        self._append_log_record('SYS', '', 'OTA 状态切换', '已进入 BOOT 等待 0xC2 协商')

    def _append_log(self, rec_type):
        self.engine.log.append_record(rec_type)

    def _bad_slot(self):
        target = self.engine.log.latest_slot()
        if target is not None:
            self.engine.log.inject_bad_crc(target)
            self._append_log_record('SYS', '', '日志坏槽注入', f'已对槽 #{target} 注入 CRC 错误')

    def _reset_log(self):
        self.engine.log.reset(b'\x5A', time.monotonic(), external_bms=False)

    def _enter_calib(self):
        self.engine.calib.handle(bytes([0x00, 0x01]) + (0x48505043).to_bytes(4, 'little'),
                                 time.monotonic())

    def _abort_calib(self):
        self.engine.calib.handle(bytes([0x02]), time.monotonic())

    def _bal_status(self):
        frames = self.engine.balance.handle(bytes([0x00]), time.monotonic())
        if frames:
            self._append_log_record('SYS', '', '均衡快照', f'{len(frames[0][1])} 字节')

    def _bal_off(self):
        payload = bytes([0x01, 0x03]) + (0x42414C44).to_bytes(4, 'little') + bytes(4)
        self.engine.balance.handle(payload, time.monotonic())

    def _sox_default(self):
        self.engine.sox.handle(bytes([0x00, 0xFA, 0x00, 0x04]))

    def _sox_off(self):
        self.engine.sox.handle(bytes([0x00, 0x00, 0x00, 0x04]))

    def _push_plot(self):
        pkts = self.engine.poll_async_packets(time.monotonic() + 1.0)
        if pkts:
            self._write(pkts)
        else:
            self._append_log_record('SYS', '', '主动推送',
                                    '当前 Profile 无待推送异步帧（0xEE 仅 MPPT V1 支持）')

    def _clear_latch(self):
        self.engine.health.latch_mask = 0
        self.engine.health.active_mask = 0

    # ==================================================================
    def _on_close(self):
        for attr in ('_drain_after', '_tick_after'):
            after_id = getattr(self, attr, None)
            if after_id:
                self.root.after_cancel(after_id)
                setattr(self, attr, None)
        if self._host_popup_frame is not None:
            self._host_popup_frame.close()
            self._host_popup_frame = None
        if self._host_popup is not None and self._host_popup.winfo_exists():
            self._host_popup.destroy()
            self._host_popup = None
        if self.host_tester is not None:
            self.host_tester.close()
        if self.transport is not None:
            self._close_link()
        self.root.destroy()
