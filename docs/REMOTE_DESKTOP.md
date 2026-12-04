# Y 窗口协助

控制端通过 Y 协议接收对方选定的 Windows 窗口画面。被控端有独立的 Win32 窗口，可以仅分享画面，也可以为本次会话开启键鼠。控制台显示每个已校验的画面、静止时省下的传输和最近取帧耗时。

## CLI 优先联调

启动两个程序前，准备 32 字节的随机密钥文件。选一个本机端口作为被控端监听端口。

```powershell
$key = Join-Path $env:LOCALAPPDATA 'y-desktop.key'
python -c "import secrets, sys; open(sys.argv[1], 'xb').write(secrets.token_bytes(32))" $key
.\desktop-host.exe 49032 $key
```

在另一个终端确认被控端对当前密钥响应，再请求一帧并保存 BMP。

```powershell
.\desktop-client.exe 49032 $key status
.\desktop-client.exe 49032 $key snapshot .\window.bmp
```

被控端可以按标题筛选窗口。筛选后若只剩一个结果，列表会选中该窗口。确认列表里的窗口，再点「允许会话」。只有批准后控制端才会接收画面。`snapshot` 校验尺寸与 CRC32，再替换输出文件。

## 控制台

```powershell
.\desktop-client.exe 49032 $key view
```

被控端为每次会话选择窗口。勾选「允许键盘和鼠标操作」再批准，控制端才会把鼠标左键、拖动、文字和导航键交付给那个窗口。任一端可通过「断开」结束。控制端可以临时暂停键鼠而保持画面。窗口被关闭或最小化后，被控端会停止当前会话。

此版共享的是选中窗口的客户区，分辨率最高 640×360。标准 Win32 控件适于联调。依赖 GPU 合成或无独立窗口句柄的控件可能无法通过这套采集和输入接口正常工作。

被控端将所选窗口的画面按字节分块，控制端在 Y 的 `ByteBuffer` 中收齐一帧并校验 CRC32。保存时把打包缓冲区写入位图文件，显示时把完整缓冲区提交给 Win32 窗口。

## 架构与编译

`AttendedDesktopHost` 和 `AttendedDesktopClient` 负责鉴权、批准等待、连接生命周期、帧协议、CRC32、取帧调度、输入事件和命令行入口。`lib/desktop.y` 的 Windows 原生后端负责采集所选窗口的客户区、绘制会话界面，并把获准的输入交付给该窗口。两端是独立的可执行程序。

```powershell
python main.py examples/remote_desktop_host.y --target x86_64-windows --windows-gui --cc zig -o output/desktop-host.exe
python main.py examples/remote_desktop_client.y --target x86_64-windows --cc zig -o output/desktop-client.exe
```

服务监听回环地址。跨机器测试时，可将客户端的本机端口通过已有 SSH 连接转发到被控端的本机端口。
