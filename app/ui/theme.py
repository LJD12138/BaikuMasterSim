# -*- coding: utf-8 -*-
"""
theme.py - 统一的 Tkinter/ttk 现代浅色工程工作台主题与常用组件样式

基于 Tk 8.6 内置 clam 主题定制配色、字号、圆润留白与暗色报文终端，
不引入任何第三方 GUI 依赖。
"""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk

# 浅色工业工程工作台色板
COLORS = {
    'bg': '#F1F5F9',            # 主画布底色 (Slate-100)
    'surface': '#FFFFFF',       # 卡片底色
    'surface_alt': '#F8FAFC',   # 次级底色 / 斑马纹
    'border': '#CBD5E1',        # 常规边框 (Slate-300)
    'border_soft': '#E2E8F0',   # 轻量分割线 (Slate-200)
    'header_bg': '#0F172A',     # 顶部状态头底色 (Slate-900)
    'header_fg': '#F8FAFC',     # 顶部标题文字
    'header_muted': '#94A3B8',  # 顶部次级文字

    'text': '#0F172A',          # 主文字
    'text_sub': '#475569',      # 次级文字
    'text_muted': '#64748B',    # 说明文字

    'primary': '#2563EB',       # 主交互蓝 (Blue-600)
    'primary_hover': '#1D4ED8',
    'primary_soft': '#DBEAFE',
    'primary_fg': '#FFFFFF',

    'success': '#059669',       # 正常/在线/充电 (Emerald-600)
    'success_soft': '#D1FAE5',
    'success_text': '#065F46',

    'warning': '#D97706',       # 预警/放电/升级 (Amber-600)
    'warning_soft': '#FEF3C7',
    'warning_text': '#92400E',

    'danger': '#DC2626',        # 故障/断开 (Red-600)
    'danger_hover': '#B91C1C',
    'danger_soft': '#FEE2E2',
    'danger_text': '#991B1B',

    'neutral_soft': '#E2E8F0',
    'neutral_text': '#334155',

    # 暗色报文终端
    'term_bg': '#0F172A',
    'term_fg': '#E2E8F0',
    'term_select': '#1E3A5F',
    'tag_ts': '#64748B',
    'tag_rx': '#38BDF8',
    'tag_tx': '#34D399',
    'tag_push': '#C084FC',
    'tag_sys': '#FBBF24',
    'tag_err': '#FB7185',
    'tag_cmd': '#F8FAFC',
    'tag_hex': '#94A3B8',
}

FONT_UI = ('Microsoft YaHei UI', 9)
FONT_UI_BOLD = ('Microsoft YaHei UI', 9, 'bold')
FONT_TITLE = ('Microsoft YaHei UI', 11, 'bold')
FONT_SECTION = ('Microsoft YaHei UI', 9, 'bold')
FONT_SMALL = ('Microsoft YaHei UI', 8)
FONT_MONO = ('Consolas', 9)
FONT_MONO_BOLD = ('Consolas', 10, 'bold')
FONT_KPI = ('Consolas', 13, 'bold')


def apply_theme(root: tk.Misc) -> ttk.Style:
    """应用统一 ttk 样式；在主窗口或独立上位机窗口启动时调用一次。"""
    style = ttk.Style(root)
    if 'clam' in style.theme_names():
        style.theme_use('clam')

    c = COLORS
    root.configure(bg=c['bg'])
    root.option_add('*Font', FONT_UI)
    root.option_add('*TCombobox*Listbox.font', FONT_UI)
    root.option_add('*TCombobox*Listbox.background', c['surface'])
    root.option_add('*TCombobox*Listbox.foreground', c['text'])
    root.option_add('*TCombobox*Listbox.selectBackground', c['primary'])
    root.option_add('*TCombobox*Listbox.selectForeground', c['primary_fg'])

    style.configure('.', background=c['bg'], foreground=c['text'], font=FONT_UI,
                    bordercolor=c['border'], lightcolor=c['surface'],
                    darkcolor=c['border'], focuscolor=c['primary'])

    style.configure('TFrame', background=c['bg'])
    style.configure('Card.TFrame', background=c['surface'])
    style.configure('Tile.TFrame', background=c['surface_alt'])
    style.configure('Header.TFrame', background=c['header_bg'])
    style.configure('Toolbar.TFrame', background=c['surface'])
    style.configure('Status.TFrame', background=c['surface'])

    style.configure('TLabel', background=c['bg'], foreground=c['text'], font=FONT_UI)
    style.configure('Card.TLabel', background=c['surface'], foreground=c['text'], font=FONT_UI)
    style.configure('CardSub.TLabel', background=c['surface'], foreground=c['text_sub'], font=FONT_SMALL)
    style.configure('CardTitle.TLabel', background=c['surface'], foreground=c['text'], font=FONT_SECTION)
    style.configure('TileLabel.TLabel', background=c['surface_alt'], foreground=c['text_muted'], font=FONT_SMALL)
    style.configure('TileValue.TLabel', background=c['surface_alt'], foreground=c['text'], font=FONT_KPI)
    style.configure('HeaderTitle.TLabel', background=c['header_bg'], foreground=c['header_fg'], font=FONT_TITLE)
    style.configure('HeaderSub.TLabel', background=c['header_bg'], foreground=c['header_muted'], font=FONT_SMALL)
    style.configure('Status.TLabel', background=c['surface'], foreground=c['text_sub'], font=FONT_SMALL)

    style.configure('TSeparator', background=c['border_soft'])
    style.configure('TPanedwindow', background=c['bg'])
    style.configure('Sash', sashthickness=6, gripcount=0, background=c['bg'])

    # 常规按钮（浅灰底 + 清晰 1px 边框，在白底卡片上辨识度高）
    style.configure('TButton', background='#F1F5F9', foreground=c['text'],
                    bordercolor=c['border'], borderwidth=1, padding=(10, 4),
                    relief='solid', font=FONT_UI)
    style.map('TButton',
              background=[('disabled', c['surface_alt']), ('pressed', '#CBD5E1'),
                          ('active', '#E2E8F0')],
              foreground=[('disabled', c['text_muted'])],
              bordercolor=[('active', '#94A3B8'), ('disabled', c['border_soft'])])

    # 主操作按钮（蓝色）
    style.configure('Primary.TButton', background=c['primary'], foreground=c['primary_fg'],
                    bordercolor=c['primary'], borderwidth=1, padding=(12, 4),
                    relief='solid', font=FONT_UI_BOLD)
    style.map('Primary.TButton',
              background=[('disabled', c['border']), ('pressed', c['primary_hover']),
                          ('active', c['primary_hover'])],
              foreground=[('disabled', c['surface'])])

    # 危险/关闭按钮（红色）
    style.configure('Danger.TButton', background=c['danger'], foreground=c['primary_fg'],
                    bordercolor=c['danger'], borderwidth=1, padding=(12, 4),
                    relief='solid', font=FONT_UI_BOLD)
    style.map('Danger.TButton',
              background=[('disabled', c['border']), ('pressed', c['danger_hover']),
                          ('active', c['danger_hover'])])

    # 柔红按钮（清除故障等）
    style.configure('SoftDanger.TButton', background=c['danger_soft'], foreground=c['danger_text'],
                    bordercolor='#FCA5A5', borderwidth=1, padding=(10, 4),
                    relief='solid', font=FONT_UI_BOLD)
    style.map('SoftDanger.TButton',
              background=[('pressed', '#FECACA'), ('active', '#FECACA')])

    # 顶部深色栏按钮
    style.configure('Header.TButton', background='#1E293B', foreground='#E2E8F0',
                    bordercolor='#475569', borderwidth=1, padding=(10, 3),
                    relief='solid', font=FONT_SMALL)
    style.map('Header.TButton',
              background=[('pressed', '#334155'), ('active', '#334155')],
              bordercolor=[('active', '#94A3B8')])

    # 选中工况按钮
    style.configure('ActiveChip.TButton', background=c['primary_soft'], foreground=c['primary'],
                    bordercolor=c['primary'], borderwidth=1, padding=(8, 4),
                    relief='solid', font=FONT_UI_BOLD)
    style.map('ActiveChip.TButton',
              background=[('active', '#BFDBFE')])

    style.configure('Chip.TButton', background=c['surface_alt'], foreground=c['text'],
                    bordercolor=c['border'], borderwidth=1, padding=(8, 4),
                    relief='solid', font=FONT_UI)
    style.map('Chip.TButton',
              background=[('active', '#E2E8F0')],
              bordercolor=[('active', '#94A3B8')])

    # 复选框
    style.configure('TCheckbutton', background=c['surface'], foreground=c['text'],
                    indicatorcolor=c['surface'], font=FONT_UI)
    style.map('TCheckbutton',
              background=[('active', c['surface'])],
              indicatorcolor=[('selected', c['primary']), ('active', c['primary_soft'])])

    style.configure('Bg.TCheckbutton', background=c['bg'], foreground=c['text'], font=FONT_UI)
    style.map('Bg.TCheckbutton',
              background=[('active', c['bg'])],
              indicatorcolor=[('selected', c['primary'])])

    # 输入框 / 下拉框 / Spinbox
    style.configure('TEntry', fieldbackground=c['surface'], foreground=c['text'],
                    bordercolor=c['border'], lightcolor=c['border'],
                    darkcolor=c['border'], padding=(6, 3))
    style.map('TEntry', bordercolor=[('focus', c['primary'])])

    style.configure('TCombobox', fieldbackground=c['surface'], background=c['surface_alt'],
                    foreground=c['text'], bordercolor=c['border'], arrowcolor=c['text_sub'],
                    padding=(5, 3))
    style.map('TCombobox',
              fieldbackground=[('readonly', c['surface']), ('disabled', c['bg'])],
              foreground=[('disabled', c['text_muted'])],
              bordercolor=[('focus', c['primary']), ('active', c['primary'])])

    style.configure('TSpinbox', fieldbackground=c['surface'], background=c['surface_alt'],
                    foreground=c['text'], bordercolor=c['border'], arrowcolor=c['text_sub'],
                    padding=(5, 3))
    style.map('TSpinbox', bordercolor=[('focus', c['primary'])])

    # 滑块
    style.configure('Horizontal.TScale', background=c['surface'], troughcolor=c['border_soft'],
                    bordercolor=c['border'], sliderrelief='flat')

    # 进度条
    style.configure('Primary.Horizontal.TProgressbar', troughcolor=c['border_soft'],
                    background=c['primary'], bordercolor=c['border_soft'],
                    lightcolor=c['primary'], darkcolor=c['primary'], thickness=10)
    style.configure('Success.Horizontal.TProgressbar', troughcolor=c['border_soft'],
                    background=c['success'], bordercolor=c['border_soft'],
                    lightcolor=c['success'], darkcolor=c['success'], thickness=10)
    style.configure('Warning.Horizontal.TProgressbar', troughcolor=c['border_soft'],
                    background=c['warning'], bordercolor=c['border_soft'],
                    lightcolor=c['warning'], darkcolor=c['warning'], thickness=10)
    style.configure('Danger.Horizontal.TProgressbar', troughcolor=c['border_soft'],
                    background=c['danger'], bordercolor=c['border_soft'],
                    lightcolor=c['danger'], darkcolor=c['danger'], thickness=10)

    # Notebook 标签页
    style.configure('TNotebook', background=c['bg'], borderwidth=0, tabmargins=(2, 4, 2, 0))
    style.configure('TNotebook.Tab', background=c['border_soft'], foreground=c['text_sub'],
                    padding=(14, 7), borderwidth=0, font=FONT_UI_BOLD)
    style.map('TNotebook.Tab',
              background=[('selected', c['surface']), ('active', '#E8EEF6')],
              foreground=[('selected', c['primary']), ('active', c['text'])],
              expand=[('selected', (0, 0, 0, 1))])

    # Treeview 数据表
    style.configure('Treeview', background=c['surface'], fieldbackground=c['surface'],
                    foreground=c['text'], rowheight=26, borderwidth=0, font=FONT_UI)
    style.configure('Treeview.Heading', background=c['surface_alt'], foreground=c['text_sub'],
                    bordercolor=c['border_soft'], relief='flat', padding=(8, 6),
                    font=FONT_UI_BOLD)
    style.map('Treeview.Heading', background=[('active', c['border_soft'])])
    style.map('Treeview',
              background=[('selected', c['primary_soft'])],
              foreground=[('selected', c['primary'])])

    # 滚动条
    style.configure('Vertical.TScrollbar', background=c['border'], troughcolor=c['surface_alt'],
                    bordercolor=c['surface_alt'], arrowcolor=c['text_muted'], width=11)
    style.map('Vertical.TScrollbar', background=[('active', c['text_muted'])])
    style.configure('Horizontal.TScrollbar', background=c['border'], troughcolor=c['surface_alt'],
                    bordercolor=c['surface_alt'], arrowcolor=c['text_muted'], width=11)
    style.map('Horizontal.TScrollbar', background=[('active', c['text_muted'])])

    return style


def make_card(parent: tk.Misc, title: str = '', subtitle: str = '',
              pad: tuple = (12, 10)):
    """创建带 1px 细边框与可选标题栏的白色卡片容器，返回 (outer, body)。"""
    c = COLORS
    outer = tk.Frame(parent, bg=c['surface'], highlightbackground=c['border_soft'],
                     highlightthickness=1, bd=0)
    if title:
        head = tk.Frame(outer, bg=c['surface'])
        head.pack(fill='x', padx=pad[0], pady=(pad[1], 6))
        tk.Label(head, text=title, bg=c['surface'], fg=c['text'],
                 font=FONT_SECTION).pack(side='left')
        if subtitle:
            tk.Label(head, text=subtitle, bg=c['surface'], fg=c['text_muted'],
                     font=FONT_SMALL).pack(side='right')
        tk.Frame(outer, bg=c['border_soft'], height=1).pack(fill='x', padx=pad[0])

    body = tk.Frame(outer, bg=c['surface'])
    top_pad = 8 if title else pad[1]
    body.pack(fill='both', expand=True, padx=pad[0], pady=(top_pad, pad[1]))
    return outer, body


def make_badge(parent: tk.Misc, text: str = '', bg: str = None, fg: str = None,
               padx: int = 8, pady: int = 2) -> tk.Label:
    """创建胶囊风格状态徽标。"""
    c = COLORS
    return tk.Label(parent, text=text, bg=bg or c['neutral_soft'], fg=fg or c['neutral_text'],
                    font=FONT_SMALL, padx=padx, pady=pady)


def pad_display(text: str, width: int) -> str:
    """按东亚等宽显示列数右补空格，确保中英混排终端列严格对齐。"""
    import unicodedata
    w = sum(2 if unicodedata.east_asian_width(ch) in ('W', 'F') else 1 for ch in text)
    return text + ' ' * max(1, width - w)


def configure_log_tags(text_widget: tk.Text) -> None:
    """配置暗色报文终端的配色与语义标签。"""
    c = COLORS
    text_widget.configure(
        bg=c['term_bg'], fg=c['term_fg'], insertbackground=c['term_fg'],
        selectbackground=c['term_select'], selectforeground=c['term_fg'],
        relief='flat', bd=0, padx=10, pady=8, font=FONT_MONO,
    )
    text_widget.tag_configure('ts', foreground=c['tag_ts'])
    text_widget.tag_configure('RX', foreground=c['tag_rx'], font=FONT_MONO_BOLD)
    text_widget.tag_configure('TX', foreground=c['tag_tx'], font=FONT_MONO_BOLD)
    text_widget.tag_configure('PUSH', foreground=c['tag_push'], font=FONT_MONO_BOLD)
    text_widget.tag_configure('SYS', foreground=c['tag_sys'], font=FONT_MONO_BOLD)
    text_widget.tag_configure('ERR', foreground=c['tag_err'], font=FONT_MONO_BOLD)
    text_widget.tag_configure('cmd', foreground=c['tag_cmd'], font=FONT_MONO_BOLD)
    text_widget.tag_configure('summary', foreground=c['term_fg'])
    text_widget.tag_configure('hex', foreground=c['tag_hex'])
