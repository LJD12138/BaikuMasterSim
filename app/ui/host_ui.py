# -*- coding: utf-8 -*-
"""
host_ui.py - 内置上位机面板

可嵌入 --lab 单窗口，也可通过 --host-gui 或主界面快捷按钮独立启动。
通过 TCP 连接模拟器串口桥，提供 Profile 选择、预设指令/原始帧发送、
周期轮询与暗色高亮报文终端；收发等待在后台线程执行，不阻塞 UI。
"""

from __future__ import annotations

import queue
import threading
import time
import tkinter as tk
from tkinter import ttk

from ..host_client import HostClient
from ..simulator.engine import CMD_NAME_MAP
from ..simulator.profile import (
    DEVICE_BMS, DEVICE_HOST, DEVICE_MPPT, LINK_EXTERNAL, LINK_INTERNAL,
    ROLE_MASTER, ROLE_SLAVE, VERSION_CHOICES, build_profile,
)
from ..transport import build_demo_commands, console_addr
from .theme import (
    COLORS, FONT_MONO, FONT_SMALL, FONT_UI_BOLD,
    apply_theme, configure_log_tags, make_badge, make_card, pad_display,
)

NO_REPLY_CMDS = {0x00, 0xC7, 0xC8}


class HostTesterFrame(tk.Frame):
    def __init__(self, parent, profile_getter=None, embedded: bool = False):
        super().__init__(parent, bg=COLORS['bg'])
        self.profile_getter = profile_getter
        self.embedded = embedded
        self.client = None
        self.profile = profile_getter() if profile_getter else build_profile(DEVICE_HOST, 'v2')
        self.commands = []
        self.poll_after = None
        self.poll_index = 0
        self.tx_count = 0
        self.rx_count = 0

        self._tx_queue: queue.Queue = queue.Queue()
        self._ui_queue: queue.Queue = queue.Queue()
        self._worker_stop = threading.Event()
        self._worker = threading.Thread(target=self._send_worker, daemon=True)
        self._worker.start()

        self._build()
        self.set_profile(self.profile)
        self._drain_after = self.after(60, self._drain_timer)

    # ------------------------------------------------------------------
    def _build(self):
        c = COLORS
        pad_outer = tk.Frame(self, bg=c['bg'])
        pad_outer.pack(fill='both', expand=True, padx=10, pady=10)

        # 顶部连接与协议配置卡片
        conn_card, conn_body = make_card(pad_outer, '连接与目标配置', pad=(12, 8))
        conn_card.pack(fill='x', pady=(0, 8))

        row1 = tk.Frame(conn_body, bg=c['surface'])
        row1.pack(fill='x')
        ttk.Label(row1, text='主机地址', style='Card.TLabel').pack(side='left')
        self.host_var = tk.StringVar(value='127.0.0.1')
        ttk.Entry(row1, textvariable=self.host_var, width=14, font=FONT_MONO).pack(side='left', padx=(6, 10))

        ttk.Label(row1, text='端口', style='Card.TLabel').pack(side='left')
        self.port_var = tk.StringVar(value='7000')
        ttk.Entry(row1, textvariable=self.port_var, width=7, font=FONT_MONO).pack(side='left', padx=(6, 10))

        self.conn_btn = ttk.Button(row1, text='连接', width=8, style='Primary.TButton',
                                   command=self._toggle_connect)
        self.conn_btn.pack(side='left', padx=(0, 10))

        self.status_badge = make_badge(row1, '○ 未连接', c['neutral_soft'], c['neutral_text'])
        self.status_badge.pack(side='left')

        self.addr_badge = make_badge(row1, '目标 0x20', c['primary_soft'], c['primary'])
        self.addr_badge.pack(side='right')

        if not self.embedded:
            tk.Frame(conn_body, bg=c['border_soft'], height=1).pack(fill='x', pady=8)
            prof = tk.Frame(conn_body, bg=c['surface'])
            prof.pack(fill='x')
            ttk.Label(prof, text='设备', style='Card.TLabel').pack(side='left')
            self.device_var = tk.StringVar(value=DEVICE_HOST)
            dev_box = ttk.Combobox(prof, textvariable=self.device_var, width=8,
                                   state='readonly', values=[DEVICE_HOST, DEVICE_BMS, DEVICE_MPPT])
            dev_box.pack(side='left', padx=(5, 10))
            dev_box.bind('<<ComboboxSelected>>', lambda _e: self._on_profile_ui())

            ttk.Label(prof, text='版本', style='Card.TLabel').pack(side='left')
            self.version_var = tk.StringVar(value='v2')
            self.version_box = ttk.Combobox(prof, textvariable=self.version_var, width=7,
                                            state='readonly', values=VERSION_CHOICES[DEVICE_HOST])
            self.version_box.pack(side='left', padx=(5, 10))
            self.version_box.bind('<<ComboboxSelected>>', lambda _e: self._on_profile_ui())

            ttk.Label(prof, text='角色', style='Card.TLabel').pack(side='left')
            self.role_var = tk.StringVar(value=ROLE_MASTER)
            self.role_box = ttk.Combobox(prof, textvariable=self.role_var, width=8,
                                         state='disabled', values=[ROLE_MASTER])
            self.role_box.pack(side='left', padx=(5, 10))
            self.role_box.bind('<<ComboboxSelected>>', lambda _e: self._on_profile_ui())

            ttk.Label(prof, text='链路', style='Card.TLabel').pack(side='left')
            self.link_var = tk.StringVar(value=LINK_EXTERNAL)
            self.link_box = ttk.Combobox(prof, textvariable=self.link_var, width=9,
                                         state='disabled', values=[LINK_EXTERNAL])
            self.link_box.pack(side='left', padx=(5, 0))
            self.link_box.bind('<<ComboboxSelected>>', lambda _e: self._on_profile_ui())

        # 指令发送与轮询卡片
        ctrl_card, ctrl_body = make_card(pad_outer, '指令发送与周期轮询', pad=(12, 8))
        ctrl_card.pack(fill='x', pady=(0, 8))

        cmd_row = tk.Frame(ctrl_body, bg=c['surface'])
        cmd_row.pack(fill='x', pady=(0, 6))
        ttk.Label(cmd_row, text='预设指令', style='Card.TLabel', width=8).pack(side='left')
        self.cmd_var = tk.StringVar()
        self.cmd_box = ttk.Combobox(cmd_row, textvariable=self.cmd_var, width=28, state='readonly')
        self.cmd_box.pack(side='left', padx=(4, 6))
        ttk.Button(cmd_row, text='发送指令', style='Primary.TButton',
                   command=self._send_selected).pack(side='left', padx=(0, 6))
        ttk.Button(cmd_row, text='依次发送全部', command=self._send_all_once).pack(side='left')

        raw_row = tk.Frame(ctrl_body, bg=c['surface'])
        raw_row.pack(fill='x', pady=(0, 6))
        ttk.Label(raw_row, text='原始帧', style='Card.TLabel', width=8).pack(side='left')
        ttk.Label(raw_row, text='CMD', style='CardSub.TLabel').pack(side='left', padx=(4, 3))
        self.raw_cmd_var = tk.StringVar(value='07')
        ttk.Entry(raw_row, textvariable=self.raw_cmd_var, width=5, font=FONT_MONO).pack(side='left', padx=(0, 8))
        ttk.Label(raw_row, text='载荷(HEX)', style='CardSub.TLabel').pack(side='left', padx=(0, 4))
        self.raw_payload_var = tk.StringVar(value='00')
        raw_entry = ttk.Entry(raw_row, textvariable=self.raw_payload_var, width=32, font=FONT_MONO)
        raw_entry.pack(side='left', padx=(0, 6), fill='x', expand=True)
        raw_entry.bind('<Return>', lambda _e: self._send_raw())
        ttk.Button(raw_row, text='发送原始帧', command=self._send_raw).pack(side='left')

        poll_row = tk.Frame(ctrl_body, bg=c['surface'])
        poll_row.pack(fill='x')
        ttk.Label(poll_row, text='周期轮询', style='Card.TLabel', width=8).pack(side='left')
        ttk.Label(poll_row, text='间隔(ms)', style='CardSub.TLabel').pack(side='left', padx=(4, 4))
        self.interval_var = tk.StringVar(value='1000')
        ttk.Spinbox(poll_row, from_=100, to=10000, increment=100, width=7,
                    textvariable=self.interval_var).pack(side='left', padx=(0, 8))
        self.poll_btn = ttk.Button(poll_row, text='开始轮询', width=10, command=self._toggle_poll)
        self.poll_btn.pack(side='left', padx=(0, 6))
        ttk.Button(poll_row, text='清空报文', command=self._clear_log).pack(side='left')

        self.count_label = tk.Label(poll_row, text='TX 0  |  RX 0', bg=c['surface'],
                                    fg=c['text_muted'], font=FONT_SMALL)
        self.count_label.pack(side='right')

        # 报文终端卡片
        log_card, log_body = make_card(pad_outer, '收发报文记录', '支持 Ctrl+C 复制', pad=(10, 8))
        log_card.pack(fill='both', expand=True)

        term_wrap = tk.Frame(log_body, bg=c['term_bg'])
        term_wrap.pack(fill='both', expand=True)
        self.log_text = tk.Text(term_wrap, height=12, wrap='none', state='disabled')
        configure_log_tags(self.log_text)
        yscroll = ttk.Scrollbar(term_wrap, orient='vertical', command=self.log_text.yview)
        xscroll = ttk.Scrollbar(term_wrap, orient='horizontal', command=self.log_text.xview)
        self.log_text.configure(yscrollcommand=yscroll.set, xscrollcommand=xscroll.set)

        self.log_text.grid(row=0, column=0, sticky='nsew')
        yscroll.grid(row=0, column=1, sticky='ns')
        xscroll.grid(row=1, column=0, sticky='ew')
        term_wrap.rowconfigure(0, weight=1)
        term_wrap.columnconfigure(0, weight=1)

    # ------------------------------------------------------------------
    def _on_profile_ui(self):
        device = self.device_var.get()
        versions = VERSION_CHOICES.get(device, [])
        self.version_box['values'] = versions
        if self.version_var.get() not in versions and versions:
            self.version_var.set(versions[0])
        version = self.version_var.get()
        roles = ([ROLE_MASTER, ROLE_SLAVE] if device == DEVICE_BMS and version in ('v1', 'v2')
                 else [ROLE_MASTER])
        self.role_box['values'] = roles
        if self.role_var.get() not in roles:
            self.role_var.set(roles[0])
        links = ([LINK_EXTERNAL] if self.role_var.get() == ROLE_SLAVE or device != DEVICE_BMS
                 else [LINK_EXTERNAL, LINK_INTERNAL])
        self.link_box['values'] = links
        if self.link_var.get() not in links:
            self.link_var.set(links[0])
        self.role_box.configure(state='readonly' if len(roles) > 1 else 'disabled')
        self.link_box.configure(state='readonly' if len(links) > 1 else 'disabled')
        self.set_profile(build_profile(device, version, role=self.role_var.get(),
                                       link=self.link_var.get()))

    def set_profile(self, profile):
        self.profile = profile
        self.commands = build_demo_commands(profile)
        labels = [f'{label}  (0x{cmd:02X})' for label, cmd, _ in self.commands]
        self.cmd_box['values'] = labels
        if labels:
            self.cmd_var.set(labels[0])
        self.addr_badge.configure(text=f'目标 ADDR 0x{console_addr(profile):02X}')

    # ------------------------------------------------------------------
    def set_endpoint(self, host: str, port: int):
        self.host_var.set(host)
        self.port_var.set(str(port))

    def connect(self, host: str = None, port: int = None):
        if self.client is not None:
            return
        c = COLORS
        host = (host or self.host_var.get()).strip()
        try:
            port_num = int(port if port is not None else self.port_var.get().strip())
            self.client = HostClient(host, port_num)
        except (OSError, ValueError) as exc:
            self.status_badge.configure(text='✕ 连接失败', bg=c['danger_soft'], fg=c['danger_text'])
            self._append_log('ERR', '', str(exc))
            return
        self.host_var.set(host)
        self.port_var.set(str(port_num))
        self.status_badge.configure(text=f'● 已连接 {host}:{port_num}',
                                    bg=c['success_soft'], fg=c['success_text'])
        self.conn_btn.configure(text='断开', style='Danger.TButton')
        self._append_log('SYS', '连接建立',
                         f'{host}:{port_num}，目标地址 0x{console_addr(self.profile):02X}')

    def disconnect(self):
        c = COLORS
        self._stop_poll()
        self._clear_tx_queue()
        if self.client is not None:
            self.client.close()
            self.client = None
        self.status_badge.configure(text='○ 未连接', bg=c['neutral_soft'], fg=c['neutral_text'])
        self.conn_btn.configure(text='连接', style='Primary.TButton')
        self._append_log('SYS', '连接断开', '')

    def _toggle_connect(self):
        if self.client is None:
            self.connect()
        else:
            self.disconnect()

    # ------------------------------------------------------------------
    def _send_selected(self):
        idx = self.cmd_box.current()
        if idx < 0 or idx >= len(self.commands):
            return
        _label, cmd, payload = self.commands[idx]
        self._enqueue_send(cmd, payload)

    def _send_all_once(self):
        if self.client is None:
            self._append_log('ERR', '未连接', '请先点击“连接”')
            return
        for _label, cmd, payload in self.commands:
            self._enqueue_send(cmd, payload)

    def _send_raw(self):
        try:
            cmd = int(self.raw_cmd_var.get().strip(), 16)
            raw_hex = self.raw_payload_var.get().replace(' ', '').strip()
            payload = bytes.fromhex(raw_hex) if raw_hex else b''
        except ValueError as exc:
            self._append_log('ERR', '帧格式错误', str(exc))
            return
        self._enqueue_send(cmd, payload)

    def _enqueue_send(self, cmd: int, payload: bytes):
        if self.client is None:
            self._append_log('ERR', '未连接', '请先点击“连接”')
            return
        self._tx_queue.put((cmd, payload, self.profile))

    def _clear_tx_queue(self):
        while True:
            try:
                self._tx_queue.get_nowait()
            except queue.Empty:
                break

    def _send_worker(self):
        while not self._worker_stop.is_set():
            try:
                cmd, payload, profile = self._tx_queue.get(timeout=0.05)
            except queue.Empty:
                # 仅在工作线程空闲时排空主动推送帧，避免与 wait_for 竞态抢帧
                client = self.client
                if client is not None:
                    for frame in client.drain():
                        self._ui_queue.put(('FRAME', 'RX', frame))
                continue
            client = self.client
            if client is None:
                continue
            expected = -1 if cmd in NO_REPLY_CMDS else cmd + 1
            try:
                tx = client.send(cmd, payload, profile=profile)
                self._ui_queue.put(('FRAME', 'TX', tx))
                if expected != -1:
                    reply = client.wait_for(expected, timeout=0.6)
                    if reply is not None:
                        self._ui_queue.put(('FRAME', 'RX', reply))
                    else:
                        self._ui_queue.put(('LOG', 'SYS', f'0x{cmd:02X} 超时', '无应答'))
                for extra in client.drain():
                    self._ui_queue.put(('FRAME', 'RX', extra))
            except OSError as exc:
                self._ui_queue.put(('ERR_DISCONNECT', str(exc)))

    def _drain_timer(self):
        while True:
            try:
                item = self._ui_queue.get_nowait()
            except queue.Empty:
                break
            kind = item[0]
            if kind == 'FRAME':
                self._log_frame(item[1], item[2])
            elif kind == 'LOG':
                self._append_log(item[1], item[2], item[3])
            elif kind == 'ERR_DISCONNECT':
                self._append_log('ERR', '通信中断', item[1])
                self.disconnect()

        self._drain_after = self.after(60, self._drain_timer)

    # ------------------------------------------------------------------
    def _toggle_poll(self):
        if self.poll_after is not None:
            self._stop_poll()
            return
        if self.client is None:
            self._append_log('ERR', '未连接', '请先连接后再启动周期轮询')
            return
        self.poll_index = 0
        self.poll_btn.configure(text='停止轮询', style='Danger.TButton')
        self._poll_tick()

    def _stop_poll(self):
        if self.poll_after is not None:
            self.after_cancel(self.poll_after)
            self.poll_after = None
        self.poll_btn.configure(text='开始轮询', style='TButton')

    def _poll_tick(self):
        if not self.commands or self.client is None:
            self._stop_poll()
            return
        if self._tx_queue.qsize() < 2:
            _label, cmd, payload = self.commands[self.poll_index % len(self.commands)]
            self.poll_index += 1
            self._enqueue_send(cmd, payload)
        try:
            interval = max(100, int(self.interval_var.get() or 1000))
        except ValueError:
            interval = 1000
        self.poll_after = self.after(interval, self._poll_tick)

    # ------------------------------------------------------------------
    def _log_frame(self, direction: str, frame):
        if direction == 'TX':
            self.tx_count += 1
        elif direction == 'RX':
            self.rx_count += 1
        self.count_label.configure(text=f'TX {self.tx_count}  |  RX {self.rx_count}')
        name = CMD_NAME_MAP.get(frame.cmd, f'0x{frame.cmd:02X}')
        detail = f'ADDR=0x{frame.addr:02X} ({len(frame.payload)}B)  {frame.payload.hex(" ").upper()}'
        self._append_log(direction, name, detail)

    def _append_log(self, tag: str, title: str, detail: str):
        ts = time.strftime('%H:%M:%S')
        w = self.log_text
        w.configure(state='normal')
        w.insert('end', f'[{ts}] ', 'ts')
        w.insert('end', f'{tag:<4} ', tag if tag in ('RX', 'TX', 'SYS', 'ERR') else 'SYS')
        if title:
            w.insert('end', pad_display(title, 24), 'cmd')
        if detail:
            w.insert('end', detail, 'hex' if tag in ('RX', 'TX') else 'summary')
        w.insert('end', '\n')
        if int(w.index('end-1c').split('.')[0]) > 2000:
            w.delete('1.0', '200.0')
        w.see('end')
        w.configure(state='disabled')

    def _clear_log(self):
        self.tx_count = 0
        self.rx_count = 0
        self.count_label.configure(text='TX 0  |  RX 0')
        self.log_text.configure(state='normal')
        self.log_text.delete('1.0', 'end')
        self.log_text.configure(state='disabled')

    # ------------------------------------------------------------------
    def close(self):
        self._stop_poll()
        self._worker_stop.set()
        if getattr(self, '_drain_after', None):
            self.after_cancel(self._drain_after)
            self._drain_after = None
        if self.client is not None:
            self.client.close()
            self.client = None


class HostTesterWindow:
    def __init__(self, host: str = '127.0.0.1', port: int = 7000):
        self.root = tk.Tk()
        self.root.title('百酷上位机测试器')
        self.root.geometry('840x580')
        self.root.minsize(700, 460)
        apply_theme(self.root)
        self.frame = HostTesterFrame(self.root)
        self.frame.pack(fill='both', expand=True)
        self.frame.set_endpoint(host, port)
        self.root.protocol('WM_DELETE_WINDOW', self._on_close)

    def _on_close(self):
        self.frame.close()
        self.root.destroy()

    def run(self):
        self.root.mainloop()
