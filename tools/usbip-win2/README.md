# usbip-win2 虚拟串口驱动目录

本目录存放开源项目 **[usbip-win2](https://github.com/vadimgrn/usbip-win2)**（BSD-2-Clause 协议）的官方微软签名安装包（`USBip-0.9.8.1-x64.exe`）。

## 为什么使用 usbip-win2

- 驱动通过微软 WHLK / Attestation 签名，**Windows 11 默认即可加载，无需关闭安全启动（Secure Boot），无需开启测试签名模式**。
- 模拟器内置了纯 Python USB/IP CDC-ACM 服务端（`app/usbip_serial.py`），挂载后 Windows 会用系统自带的 `usbser.sys` 生成一个真实可用的 `COMx`。
- 上位机直接打开该 `COMx` 即可直连模拟器，不需要成对串口或额外第三方软件。

## 首次安装

运行以下命令（或在 GUI 选择 `virtual` 传输方式点击“启动虚拟串口”时按提示一键安装）：

```bash
python main.py --install-usbip
```

> 安装过程需要管理员权限（UAC），期间系统 USB 3.0 集线器会短暂重启 1~2 秒。安装完成后只需装这一次，后续启动模拟器即插即用。

## 许可

- `usbip-win2` 采用 **BSD-2-Clause** 开源许可，详见同目录 `LICENSE.txt`。
