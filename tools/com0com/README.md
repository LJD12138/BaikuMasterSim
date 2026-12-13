# com0com 安装包放置目录

## 获取安装包

1. 浏览器打开：`https://sourceforge.net/projects/com0com/files/com0com/3.0.0.0/`
2. 完成 Cloudflare 安全验证
3. 下载 `com0com-3.0.0.0-i386-and-x64-signed.zip`
4. 解压后，把 x64 signed 安装包（例如 `Setup_com0com_v3.0.0.0_W7_x64_signed.exe`）放到本目录

> SourceForge 会拦截自动下载；这一步需要人工在浏览器完成。

## 安装并创建端口对

```bash
python main.py --install-com0com
```

模拟器会：

1. 检测本机 `setupc.exe`
2. 未安装时启动本目录下的安装包（UAC）
3. 自动选择空闲 COM 号并创建一对端口
4. 把端口对保存到 `%APPDATA%\BaikuMasterSim\virtual_serial.json`

之后用 `python main.py --cli --transport virtual ...` 或 GUI 传输选 `virtual` 启动。

## 注意

- 本项目不内置驱动二进制，安装包由使用者自行下载放入。
- com0com 为第三方开源驱动，分发/商用前请确认其许可证。
- 安装与创建端口对需要管理员权限（UAC）。
- 端口对默认保留复用；删除需管理员执行 `setupc remove <序号>` 或使用设备管理器。
