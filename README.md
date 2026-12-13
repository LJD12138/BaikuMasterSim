# 百酷设备协议模拟器 (Baiku Master Simulator)

> **协议基线**：`E:\2-User_Projects\9-Docs\百酷通讯协议文档`（协议总纲 V1.3 / 公共定义 V1.1 / Host V1·V1.1·V2·V2.1 / BMS V1·V2·V3 / MPPT V1 / 固件升级与调试 / Console 开发指南）
> **技术栈**：Python 3.8+ / pyserial / tkinter / unittest，无第三方协议库
> **帧格式**：`AA | ADDR | LEN | CMD | SN | PAYLOAD | CHECK`，`LEN ∈ [3,252]`，校验为 8 位累加和取反加一，多字节整数小端

---

## 1 项目简介

在无物理硬件的情况下，按官方协议分册逐字节复现下位机应答，用于对接百酷官方 Console、迪文屏固件与产线自测。支持多设备角色 × 多协议版本 × 内外双链路，并具备异步主动推送（日志分帧流、OTA 重催）能力。

当前实现进度（对照 `docs/百酷设备协议模拟器完善方案.md` 路线图）：

| 阶段 | 内容 | 状态 |
| :--- | :--- | :--- |
| P0 | 帧编解码重构（多 ADDR / LEN 3~252 / 500ms 半包复位 / CRC16-MODBUS）、Profile 路由骨架、Host V2 全指令纠偏 | ✅ 已完成 |
| P1 | 记忆参数仓库、OTA 状态机、运行日志、健康监控、Host V1 / V1.1 / V2.1 全版本 | ✅ 已完成 |
| P2 | BMS V1 / V2 / V3 全指令（双链路、V1/V2 S 从机、SOX 遥测流、HPPC 标定、均衡调试） | ✅ 已完成 |
| P3 | MPPT V1（含 0xEE 绘图推送）、GUI/CLI 联调 | ✅ 已完成 |

> BMS V1 / V2 的 **S（从机）** 已支持外部链路及 `0x14` / `0x18` 专属载荷。V2 S 的 `0x14`、V1/V2 S 的 `0x0E` 等分册缺字段表，暂沿用 M 型布局，待实测样本校准（见 `docs/百酷设备协议模拟器完善方案.md §4.4.4`）。

---

## 2 快速开始

```bash
pip install -r requirements.txt
```

| 场景 | 命令 |
| :--- | :--- |
| 图形控制台 | `python main.py` 或双击 `run_gui.bat` |
| 单窗口实验台 | `python main.py --lab`（模拟器 + 内置上位机） |
| 独立 GUI 上位机 | `python main.py --host-gui --tcp-target 127.0.0.1:7000` |
| 独立 CLI 上位机 | `python main.py --host-cli --tcp-target 127.0.0.1:7000` |
| 交互式 CLI | 双击 `run_cli.bat`（可选 serial/tcp/demo/virtual） |
| CLI（Host V2） | `python main.py --cli --port COM3 --device host --version v2` |
| CLI（Host V2.1） | `python main.py --cli --port COM3 --version v2.1` |
| CLI（BMS V3 外部链路） | `python main.py --cli --port COM3 --device bms --version v3` |
| CLI（BMS V3 内部链路） | `python main.py --cli --port COM3 --device bms --version v3 --link internal` |
| CLI（MPPT V1） | `python main.py --cli --port COM3 --device mppt --version v1` |
| CLI（Host V1 / V1.1） | `python main.py --cli --port COM3 --device host --version v1` |
| CLI（BMS V2 内部链路） | `python main.py --cli --port COM3 --device bms --version v2 --link internal` |
| CLI（BMS V1 S 从机） | `python main.py --cli --port COM3 --device bms --version v1 --role slave` |
| CLI（BMS V2 S 从机） | `python main.py --cli --port COM3 --device bms --version v2 --role slave` |
| CLI（TCP 串口桥） | `python main.py --cli --transport tcp --tcp-bind 127.0.0.1:7000 --device host --version v2` |
| CLI（演示模式） | `python main.py --cli --transport demo --device bms --version v3` |
| 查看可用 Profile | `python main.py --profiles` |
| AI 操控（MCP） | `python main.py --mcp` |
| 全量自动化测试 | `python main.py --test` 或双击 `run_test.bat` |

CLI 参数：`--transport {serial,tcp,demo,virtual}`、`--lab`、`--host-gui`、`--host-cli`、`--tcp-target`、`--port`、`--baud`、`--tcp-bind`、`--device {host,bms,mppt}`、`--version`、`--link {external,internal}`、`--role {master,slave}`、`--ota-ver {v1,v1.1}`、`--quirks`（实装偏差仿真）、`--no-mppt-plot`（关闭 0xEE 推送）、`--mppt-accept-0x30`。

---

## 3 已实现的 Host 指令

| CMD | 功能 | V2 载荷 | V2.1 载荷 |
| :--- | :--- | :--- | :--- |
| `0x00` | 心跳 | 静默不回复 | 静默不回复 |
| `0x01→0x02` | 开关控制（对象 `0x00~0x05`） | 2B，`DevState_E`/`InOutState_E` | 2B，统一 `0/1` |
| `0x03→0x04` | 模块状态批量查询 | `n`B（`1~8`） | 已删除 |
| `0x05→0x06` | 更新时间 | 1B `0x00`，同步虚拟 RTC | 已删除 |
| `0x07→0x08` | 运行概览 | 14B | 14B |
| `0x09→0x0A` | BMS 汇总 | `0x00`→165B / `0x01`→65B | 固定 165B |
| `0x0B→0x0C` | DCAC | 67B | 67B |
| `0x0D→0x0E` | MPPT | 44B | 44B |
| `0x0F→0x10` | USB | 15B | 19B |
| `0x11→0x12` | DC 12V | 18B | 18B |
| `0x13→0x14` | System | 41B | 41B |
| `0x40→0x41` | 设置充电功率（超 `usInPwrRating` 不回） | 3B | 3B |
| `0x44→0x45` | 系统校准（`0x01` 不回复） | 3B | 2B `int16` |
| `0x80→0x81` | 读记忆参数（11 项三级寻址） | `3+n`B | 仅版本串 57B |
| `0x82→0x83` | 写记忆参数（只读/长度错回 `0xFF`） | 1B | 已删除 |
| `0x84~0x87` | Print 掩码（APP/BOOT 双区） | 5B | 5B |
| `0x88→0x89` | 系统设置 / 子模块升级入口 | 1B | 1B |
| `0x8A/0x8B` | 解锁运行日志 | 1B | 1B |
| `0xB4~0xB9` | 批量/单槽读取、重置运行日志 | 46B / 49B / 1B | 同左 |
| `0xC2~0xC8` | 固件升级 V1 / V1.1 | 见 §5 | 见 §5 |
| `0xD4/0xD5` | 系统健康监控 5 子命令 | 26/56/分页/4B | 同左 |

**静默规则**（绝不返回错误帧）：`0x00`、`0x01` 长度/对象/控制值非法、`0x40` 超功率、`0x44(0x01)`、`0x80` 未定义项、`0xB8` 钥匙错误（外部链路口径）、健康监控裁剪关闭时的 `0xD4`（`0x82` 写模块 `0x02` 按 Host V2 实装返回 `0x83 [0xFF]`）。

**`0x88` 子模块升级联动**：Host V2/V2.1 对 `0x02 BMS / 0x04 DCAC / 0x05 MEGMEET-AC / 0x06 MEGMEET-DC` 下发 `0xAAAAAAAA` 时，只把目标模块状态置为 `DevState.OTA`，Host 自身保持 `WORK`；`0x88888888` 把目标模块恢复为 `WORK`。Host V1 的 BMS 对象不回 `0x89`，V1.1（G2003）BMS 对象为空实现、无动作无响应。

---

## 3.0 四版本载荷长度指纹（Host）

| CMD | V1 | V1.1 | V2 | V2.1 |
| :--- | :--- | :--- | :--- | :--- |
| `0x08` 概览 | 14B | 14B | 14B | 14B |
| `0x0A` BMS | **140B** | **57B** | 65/165B | 165B |
| `0x0C` DCAC | **64B**（1V/0.1℃） | 67B（0.01A） | 67B（0.1A） | 67B |
| `0x0E` MPPT | **35B**（0.01V，无任务块） | 44B（输出 0） | 44B | 44B |
| `0x10` USB | **14B**（mA） | 19B | 15B | 19B |
| `0x12` DC | **12B**（mA） | 18B | 18B | 18B |
| `0x14` System | **42B** | 41B（母线极值 0） | 41B | 41B |
| `0x41` 充功 | **2B**（无对象） | 3B | 3B | 3B |
| `0x45` 校准 | **2B** u16 | **无响应** | 3B | 2B i16 |
| `0x81` 读记忆 | **110B** VerInfo | 57B（仅版本串） | `3+n` | 57B |
| `0x83` 写记忆 | **191B** | 187B | `3+n` | 已删除 |
| `0x84~0x87` Print | **4B**（无对象） | 5B | 5B | 5B |
| `0xA0~0xA3` Boot | **104B** | 已删除 | — | — |
| `0xB2/0xB3` APP 信息 | **63B** | 已删除 | — | — |

---

## 3.1 已实现的 BMS V3 指令

| CMD | 功能 | 外部链路 | 内部链路 |
| :--- | :--- | :--- | :--- |
| `0x00` | 心跳 | 静默 | 静默 |
| `0x01→0x02` | 开关（系统/限流/热管理/充放 MOS） | 5 类对象 | 仅系统 |
| `0x07→0x08` | 运行概览 | 21B | `0x10`→37B / `0x11`→137B |
| `0x09→0x0A` | BMS 参数 | `0x00`→V1 65B / 其他→V2 56B | 不响应 |
| `0x0D→0x0E` | 内置 MPPT | 29B | 不响应 |
| `0x13→0x14` | System | 52B（含 Host 段） | 不响应 |
| `0x17→0x18` | 并机任务 | `19+7N` | `19+7N` |
| `0x19→0x1A` | 并机接收记录 | 37B（ID 0~15） | 37B |
| `0x1B→0x1C` | AFE 任务 | 57B | 57B |
| `0x1D→0x1E` | AFE 采集寄存器镜像 | 78B | 78B |
| `0x40→0x41` | 设置充电功率 | ≤1600W，超限静默 | 不校验上限 |
| `0x44→0x45` | 电流校准 / RTC 同步 | 校准 3B；RTC 无响应 | 同左 |
| `0x80/0x82` | 记忆参数模块 `0x02`（12 项） | 读 `3+n` / 写 1B 结果码 | 同左 |
| `0x84/0x86` | Print 掩码 | 5B（对象 1 回 `0xFF`，已知偏差） | 同左 |
| `0x88→0x89` | 系统设置 / 跳 BOOT | 长度错回 `0xFF` | 对象不符静默 |
| `0x8A/0x8B`、`0xB4~0xB9` | 运行日志解锁 / 批量 / 单槽 / 重置 | 支持（外部链路钥匙错静默） | 同左 |
| `0xB0→0xB1` | 测试参数 | 27B（含 ADC 段） | 不响应 |
| `0xB2` | 错误日志文本流 | 原始文本 / 清空提示 | 不响应 |
| `0xC2~0xC8` | 固件升级 V1 / V1.1 | 支持 | 支持 |
| `0xD0→0xD1` | SOX 遥测流控制 | 4B | 不响应 |
| `0xD2→0xD3` | HPPC 标定控制 | 4B | 不响应 |
| `0xD4→0xD5` | 健康监控 | 5 子命令 | 同左 |
| `0xD6→0xD7` | 均衡调试 | 102B / 6B / 2B | 不响应 |
| `0xD8` | SOX 主动遥测 | 7 类流（16+n B） | 不响应 |

`0xD8` 遥测按 `usStreamMask` 的 `bit(type-1)` 使能：`0x00FA` 默认回放流（含 `0x02` 显示层）、`0x00FB` 全开；`0x07` 启动快照按 4 片推送（`659 B` 重组）。

---

## 3.2 已实现的 MPPT V1 指令

请求与应答均为 `ADDR=0xEF`（与 BMS 的 `0x10→0xEF` 不同）。

| CMD | 功能 | 载荷 |
| :--- | :--- | :--- |
| `0x01→0x02` | 充电 / 放电 / 限流开关（对象 `0x01`/`0x02`/`0x08`） | 2B；前两者回 `InOutState_E`，限流回 `0/1` |
| `0x07→0x08` | 系统概览 | 20B（比 BMS 少热管理字节，容量为 `2×uint16`） |
| `0x09→0x0A` | 电池遥测 | 64B（与 BMS `65/56B` 结构不同） |
| `0x0D→0x0E` | MPPT 输入输出 | 26B（专用任务块顺序） |
| `0x13→0x14` | 系统参数 | 51B（含 4B 函数指针预留区） |
| `0x17`/`0x1D` | Console 轮询但固件未实现 | 静默 |
| `0x40→0x41` | 设置充电功率 | **2B**，无对象字节，回显功率 |
| `0x80→0x81` | 版本与初始化信息 | 111B（旧式 1 字节请求） |
| `0x84/0x86` | Print 掩码 | 5B；`--quirks` 下兼容 Console 的 4B 请求 |
| `0x8A→0x8B` | 日志解锁 | 密钥 `0x5A`；`--quirks` 下兼容 Console 的 `0x00` |
| `0x8C→0x8D` | 电池保护记忆参数 | 48B（12 个延时字段均为 1 字节） |
| `0xB0→0xB1` | 测试参数 | 25B |
| `0xEE` | 调试绘图主动上报 | 16B（4×float，500ms 周期） |

MPPT 任务块为 `ID(1) + 入参(2) + 步骤(1) + StepWait(2) + StepRep(2) + TaskWait(2)`，与公共 `TaskDebug_T` 顺序不同，独立实现于 `mppt_codec.pack_task()`。

---

## 3.3 BMS V1 / V2 差异要点

| CMD | BMS V1（M） | BMS V2（M） |
| :--- | :--- | :--- |
| `0x08` 外部 | **20B**（并机状态 + 满充容量） | 21B（功率 **0.1W**） |
| `0x08` 内部 | `00`→30B / `01`→110B / `02`→16B | `0x10`→37B / `0x11`→137B |
| `0x0A` | **66B**（含充电通道，容量 As） | 65B（容量 As） |
| `0x0E` | **26B**（0.01V / 0.1℃） | 29B |
| `0x14` | **47B**（26 + 10 + Host 1 + 10） | 52B |
| `0x18` | **24+7N**（N≤10） | 19+7N（N>11 静默） |
| `0x1C` | **52B**（42 + 10） | 57B |
| `0x41` | 2B（内外一致，≤1600W） | 外部 2B / 内部 3B |
| `0x45` | 2B u16 | 2B u16 |
| 记忆参数 | `0x80`→110B、`0x8A`→87B、`0x8C`→48B（无 `0x82`） | `02/00/01`、`02/05/01`(60B)、`02/07/01`(89B)；`0x82` 仅校 110B |
| `0xB2` | 内部 APP 信息 **64B** | 外部原始文本日志流 |
| 高级调试 | 无 | 无（`0xD0/D2/D6/D8` 仅 V3） |

> V1 的 `0x8A/0x8B` 是 **AFE 记忆参数读取**，不是日志解锁，两者不可混用。

---

## 3.4 BMS V1 / V2 S 从机

| CMD | V1 S（请求 `0xEE`，兼容 `0xEF`） | V2 S（请求 `0x11`） |
| :--- | :--- | :--- |
| `0x07→0x08` | 20B（S 语义，单机下与 M 取值一致） | 21B |
| `0x13→0x14` | **32B**（无 `usVoltMax/Min`、无 Host 块） | 52B（分册缺 S 字段表，暂按 M 型） |
| `0x17→0x18` | **21B** 固定（`eWorkState` + `NeedOff` + `ucDestID`） | **17B** 固定（`eDevState` + `eWorkState` + `ucDestID`） |
| `0x19→0x1A` | 静默 | 静默 |
| 其余指令 | 沿用 M 型布局 | 沿用 M 型布局 |

> 应答地址：V1 S 用 `0xEE`；V2 S 用 `0xEF`。S 型无内部 Host 链路，`--link internal` 会被拒绝。  
> `--quirks` 下复现 `0x17` 后持续上报：V1 S 每 100ms、V2 每 250ms，收到其他指令立即停止。

---

## 4 目录结构

```text
app/
├── protocol/
│   ├── common.py       # 帧常量、7 套编号体系、枚举位图、校验与公共结构
│   ├── codec.py        # 0xAA 流式编解码（多 ADDR / LEN 边界 / 半包复位 / 原始字节透传）
│   ├── host_codec.py   # Host V2 / V2.1 载荷打包（逐字段对齐分册）
│   ├── bms_codec.py    # BMS V3 载荷打包（21/37/137/65/56/29/52/57/78/27B 等）
│   ├── mppt_codec.py   # MPPT V1 载荷打包（20/64/26/51/111/48/25/16B 与专用任务块）
│   ├── legacy_host_codec.py # Host V1/V1.1（140/64/35/14/12/42/110/104/191B 等）
│   └── bms_legacy_codec.py  # BMS V1/V2（M：20/66/26/47/52B；S：32/21/17B；V2：21/65/29/52/57B）
├── simulator/
│   ├── profile.py      # 设备 × 版本 × 链路 Profile 与收发地址派生
│   ├── device.py       # 统一虚拟物理模型（16 串单体、并机槽、错误位图、故障注入）
│   ├── mem_store.py    # 记忆参数仓库（三级寻址、只读拦截、长度校验）
│   ├── ota_manager.py  # 升级状态机（V1/V1.1、重复帧、2s 重催、NAK 注入）
│   ├── log_manager.py  # 环形运行日志（46B 记录 + CRC16）与 0xB2 文本流
│   ├── health_manager.py # 健康监控（2s 采样、告警锁存、5 子命令）
│   ├── sox_manager.py  # SOX 遥测流（0xD0/D1 掩码控制、0xD8 七类遥测、快照分片）
│   ├── bms_advanced.py # HPPC 标定状态机（0xD2/D3）与均衡调试（0xD6/D7）
│   ├── engine.py       # 调度引擎（帧收发、Profile 路由、异步推送泵、日志回调）
│   ├── session.py      # AI/脚本会话（引擎 + 可选传输线程 + 环形帧日志）
│   └── handlers/       # host_handler.py / bms_handler.py / mppt_handler.py
├── mcp_server.py       # MCP stdio Server（AI 工具操控入口，零第三方依赖）
├── transport.py        # 传输层（真实串口 / TCP 串口桥 / 演示脚本）
├── host_client.py      # 上位机协议客户端（TCP 回环、请求/应答匹配）
├── virtual_serial.py   # com0com 检测、端口对创建、选号与持久化
└── ui/
    ├── gui.py          # 模拟器四标签页控制台（--lab 时含上位机标签）
    └── host_ui.py      # 内置 GUI 上位机
tools/com0com/          # 放置 com0com signed 安装包（由使用者提供）
tests/
├── test_codec_and_common.py  # 帧边界、半包复位、CRC16、State_T 反逻辑
├── test_host_profiles.py     # V2/V2.1 长度指纹、静默规则、记忆参数、故障透传
├── test_transport.py         # TCP 串口桥真实套接字往返、演示脚本生成与循环
├── test_virtual_serial.py    # com0com 端口对解析、选号与配置持久化
├── test_mcp_session.py       # MCP 会话收发、状态、故障、记忆参数与 stdio 协议
└── test_ota_log_health.py    # OTA 双版本流控、日志流、健康分页与锁存
```

---

## 5 固件升级（OTA）行为要点

- `0xC2` → `0xC3` 回显后**立即追加一帧 `0xC4`**，驱动 Console 发首包。
- `V1.1`：`0xC6` 的 `SN` 携带期望下一包（第 1 包后回 `0x02`，第 255 包后回 `0x00`）；重复帧跳过写入；2s 无新包主动重催；真正乱序回 `0xC8`。
- `V1`：`0xC6` 固定 `SN=0x00`。
- `0xC7`/`0xC8` 兼容 `0B` 与 `1B(0x00)` 载荷；`0xC7` 不回复，包数 `<10` 视为失败。
- 升级应答统一 `ADDR=0xEF`（Console 仅识别 `0xEF/0xEE/0x01`）。
- 异常注入：GUI 诊断页可"注入一次 NAK"/"丢弃一次 ACK"。

### 5.1 `--quirks` 实装偏差清单

| 设备 | 偏差行为 |
| :--- | :--- |
| BMS V1 | 内部 `0x01` 连回 2 帧相同 `0x02`；S 型 `0x17` 后每 100ms 持续上报 `0x18` |
| BMS V2 | `0x17` 后每 250ms 持续上报 `0x18` |
| BMS V3 | 内部 `0x01` 仅无动作时回 `0x02`；非升级态 `0xC2` 回空载荷 `0xC3` |
| MPPT V1 | `0x84` 接受 Console 的 4B 请求；`0x8A` 接受 `0x00` 密钥 |

---

## 6 串口模拟与联调

模拟器支持四种传输方式：

| 方式 | 命令 | 说明 |
| :--- | :--- | :--- |
| serial | `--transport serial --port COM3 --baud 115200` | 真实串口或外部虚拟串口（com0com/VSPD） |
| tcp | `--transport tcp --tcp-bind 127.0.0.1:7000` | 模拟器作为 TCP 服务端，等待 Console 侧连接 |
| demo | `--transport demo` | 内置脚本按当前 Profile 自动发请求，无需串口 |
| virtual | `--transport virtual` | 托管 com0com，自动选号并复用端口对，模拟器占一端 |

### 6.1 创建虚拟串口对（com0com）

Windows 下先安装 com0com（建议 signed 版本，管理员权限）：

1. 安装后打开「com0com → Setup Command Prompt」（管理员）
2. 查看现有端口对：`setupc list`
3. 创建一对：`setupc install PortName=COM12 PortName=COM13`
4. 设备管理器出现两个 com0com 串口，COM12 与 COM13 互相连通

> 端口号选未被占用的值（如 COM12/COM13）；Windows 11 若提示驱动签名，使用 signed 版 com0com。

### 6.2 直连虚拟串口

模拟器占一端，上位机打开另一端：

```bash
pip install -r requirements.txt
python main.py --cli --transport serial --port COM12 --baud 115200 --device host --version v2
```

上位机打开 `COM13`，参数 `115200 8N1 无流控`。GUI 操作：传输=`serial`，串口=`COM12`，波特率=`115200`，点击“打开串口”。

验证：上位机发 `AA 20 04 07 00 00 F9`，应收到 `AA EF 11 08 ...`。

### 6.3 TCP 串口桥

适用于模拟器不装 pyserial、或模拟器与上位机不在同一台机器：

1. 用 com0com 创建 `COM12/COM13`
2. 启动模拟器：`python main.py --cli --transport tcp --tcp-bind 127.0.0.1:7000 ...`
3. 用 com2tcp 把 COM13 桥接到 TCP：`com2tcp --baud 115200 \\.\COM13 127.0.0.1 7000`
4. 上位机打开 `COM12`

链路：上位机 COM12 ↔ COM13 ↔ com2tcp ↔ TCP ↔ 模拟器。跨机时把 `--tcp-bind` 改为 `0.0.0.0:7000` 并放行防火墙。

Linux 可直接用 socat 创建 PTY：

```bash
socat PTY,link=/tmp/ttyV0,raw,echo=0 TCP:127.0.0.1:7000
```

上位机打开 `/tmp/ttyV0`。

### 6.4 一键虚拟串口（com0com 托管）

SourceForge 的自动下载会被 Cloudflare 安全验证拦截，需要手动下载一次：

1. 浏览器打开 `https://sourceforge.net/projects/com0com/files/com0com/3.0.0.0/`，完成安全验证
2. 下载 `com0com-3.0.0.0-i386-and-x64-signed.zip`
3. 解压，把 x64 signed 安装包（如 `Setup_com0com_v3.0.0.0_W7_x64_signed.exe`）放到 `tools/com0com/`
4. 执行安装并创建端口对：

```bash
python main.py --install-com0com
```

5. 启动模拟器：

```bash
python main.py --cli --transport virtual --device host --version v2
```

程序会：

1. 检测本机 com0com；未安装时启动 `tools/com0com/` 下的安装包（UAC）
2. 自动选择空闲 COM 号并创建端口对
3. 模拟器占用一端，终端打印“上位机请打开 COMxx”
4. 端口对保存到 `%APPDATA%\BaikuMasterSim\virtual_serial.json`，下次优先复用

GUI：传输选 `virtual`，点击“启动虚拟串口”。创建端口对需要管理员权限（UAC）。

### 6.5 内置上位机与实验台

无需外部串口/上位机，直接用项目自带上位机联调：

```bash
# 单窗口实验台：左侧模拟器控制，右侧内置上位机
python main.py --lab

# 独立 GUI 上位机（连接已运行的模拟器 TCP）
python main.py --host-gui --tcp-target 127.0.0.1:7000

# 独立 CLI 上位机：按 Profile 跑一轮请求/应答
python main.py --host-cli --tcp-target 127.0.0.1:7000 --device host --version v2
```

`--lab` 会自动在 `127.0.0.1` 随机端口启动模拟器 TCP 服务，并让内置上位机连接；切换设备/版本后上位机指令列表同步更新。

GUI（`python main.py` / `run_gui.bat`）默认传输为 `tcp`，启动时自动监听 `127.0.0.1:7000`；点击“关闭”停止监听，点击“启动 TCP”重新监听。实验台 `--lab` 使用随机端口，关闭/重开会自动断开/重连内置上位机。

### 6.6 演示模式

`--transport demo` 会按当前设备/版本/链路生成一串请求（Host 概览、BMS 参数、MPPT、健康监控等），跑完一轮后退出；GUI 的“传输=demo”会循环播放。

### 6.7 依赖

serial/virtual 模式需要 `pyserial`；tcp/demo 模式只依赖标准库。未安装 pyserial 时 CLI 会给出明确提示。

---

## 7 测试

```bash
python main.py --test
```

312 个用例覆盖：粘包/半包拆帧、`LEN=2`/`LEN=253` 拦截、500ms 复位、多 ADDR 过滤、CRC16 标准向量（`123456789`→`0x4B37`）、`State_T.bit1` 反逻辑、V2/V2.1 全指令长度指纹、静默边界、11 项记忆参数读写、故障位图透传、OTA 双版本流控与 SN 回绕、日志分帧流与 CRC 坏槽、健康监控分页与锁存清除；BMS 双链路长度指纹与静默分支、12 项记忆参数（含只读 `-3` / 长度错 `-4` / 模块不支持 `-2`）、SOX 掩码位序、快照 4 分片、HPPC 负数错误码矩阵、均衡掩码护栏；MPPT 20/64/26/51/111/48/25B 长度指纹、`0x17/0x1D` 静默、`--quirks` 下 4B Print 与 `0x00` 密钥兼容、`0xEE` 500ms 节流；Host V1/V1.1 的 140/64/35/14/12/42/110/104/191B 与已删除指令静默、V1 的 7/8 状态反转与 `0x05` 仅回显、V1/V1.1 `0x88` 全命令跳 BOOT 矩阵与 `0xA0` BootInfo 回读；BMS V1/V2 的 20/66/26/47/52B、内部链路 `00/01/02` 与 `10/11`、V1 `0x8A` 为记忆参数而非日志解锁；BMS V1/V2 S 从机的 `0x14` 32B、`0x18` 21B/17B、`0x19` 静默、`0xEE`/`0xEF` 地址与 quirks 持续上报；Host `0x88` 的 Host/BMS/DCAC/MEGMEET-AC/MEGMEET-DC 升级联动、V1/V1.1 BMS 对象无响应与长度错 `0xFF`；BMS V1 内部双帧、BMS V3 内部仅无动作回包与非升级态空 `0xC3`、日志 1Hz 自动追加；TCP 串口桥真实套接字往返与重连、演示脚本帧生成与循环、com0com 端口对解析/选号/配置持久化；MCP 会话直连收发、状态/故障/记忆参数/诊断与 stdio 协议往返。测试全部走真实编解码链路，不使用 mock。

---

## 8 AI 操控（MCP）

项目内置零依赖的 MCP stdio Server，把模拟器能力暴露成 AI 工具。Trae、Claude Desktop、Cursor 等支持 MCP 的客户端可以直接调用。

### 8.1 启动

```bash
python main.py --mcp
```

服务通过 stdin/stdout 收发换行分隔的 JSON-RPC 2.0；日志与异常只写 stderr，不会污染协议通道。

### 8.2 客户端配置

Trae 项目级配置已生成在 `.trae/mcp.json`：

```json
{
  "mcpServers": {
    "baiku-sim": {
      "command": "python",
      "args": ["E:\\2-User_Projects\\8-BaikuMasterSim\\BaikuMasterSim\\main.py", "--mcp"],
      "env": {"PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1"}
    }
  }
}
```

Claude Desktop 写入 `%APPDATA%\Claude\claude_desktop_config.json`，Cursor 写入 `.cursor/mcp.json`，`mcpServers` 结构相同。路径按实际项目位置调整；修改配置后重启客户端或重新加载 MCP。

若客户端不读取项目级配置，可在 Trae 的 MCP 设置里手动添加 stdio 服务器（命令 `python`，参数为 `main.py` 绝对路径加 `--mcp`），或把同样内容合并进全局 `%APPDATA%\Trae CN\User\mcp.json` 的 `mcpServers`。

### 8.3 工具清单

| 工具 | 作用 |
| :--- | :--- |
| `list_profiles` | 列出可用 设备×版本×角色×链路 组合与收发地址 |
| `start_simulator` / `stop_simulator` | 启动/重配/停止模拟器（none/tcp/serial/demo/virtual） |
| `set_profile` | 只切换 Profile，保留当前传输方式 |
| `get_status` | Profile、传输连接、指令统计、OTA 进度 |
| `send_command` / `send_raw` | 按 CMD+载荷或原始字节注入请求，同步返回应答 |
| `poll_async` | 取 0xEE / 0xD8 / OTA 重催 / 0xB5 等主动推送 |
| `run_demo` / `list_demo_commands` | 按 Profile 跑一轮内置演示指令 |
| `get_device_state` / `set_device_params` | 读设备状态；改 SOC、电压、电流、温度、单体等 |
| `set_switch` / `apply_scenario` | 开关对象；套用四种预设工况 |
| `inject_fault` / `clear_faults` | 注入/清除系统、BMS、AFE、单体、DCAC、MPPT、USB、DC 故障 |
| `list_memory_params` / `read_memory_param` / `write_memory_param` | 记忆参数三级寻址读写 |
| `diagnostics` | OTA NAK/丢 ACK/进 BOOT、日志坏槽/重置、HPPC、均衡、SOX、推 0xEE、健康锁存 |
| `get_log` | 最近收发日志（方向、原始帧、中文摘要） |

### 8.4 典型用法

MCP 会话是独立的无界面实例，不会接管已经打开的 GUI；两者可以并行运行。`transport=none`（默认）时 AI 直接向引擎注入帧，结果确定、适合协议回归；需要真实 Console/上位机联调时用 `transport=tcp`，模拟器会监听 `127.0.0.1:7000`。

示例指令：

- “启动 Host V2 离线模拟器，发送 0x07，汇总应答里的电压、电流和 SOC。”
- “切到 BMS V3 外部链路，注入 cell_ov，再读 0x0A 看错误位和单体极值。”
- “启动 MPPT V1 的 TCP 服务端 127.0.0.1:7000，然后取一帧 0xEE 绘图推送。”
- “用 Host V2 跑一轮内置演示指令，列出每条应答的长度和摘要。”
- “把 Host V2 的 SOC 改成 30，并打开 system 开关，再读运行概览确认。”

> MCP 进程内的设备状态在进程退出后重置；需要持久化请用记忆参数写入或自行保存 JSON。  
> 实现：`app/simulator/session.py` 是线程安全会话（引擎 + 可选传输线程 + 环形帧日志），`app/mcp_server.py` 是 stdio JSON-RPC 适配层。
