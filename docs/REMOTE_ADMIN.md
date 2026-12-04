# Y 远程管理工作区

服务端按操作者指定的目录发布文件。命令行和桌面客户端共用 `AdminClient`，可以浏览多级目录、核对文件详情与 CRC32、收发文件、查看运行指标和审计记录、管理后台校验，以及交换简短的值班消息。

独立的 [Y 窗口协助](REMOTE_DESKTOP.md) 支持经过被控端批准的实时画面和窗口内键鼠。

## 启动服务端

准备一个只由本机可信操作者维护的共享目录。可另外准备一个收件箱来接收上传。共享内容和密钥分别存放。服务端启动后输出实际监听端口，传入 `0` 可由系统分配。

在源码目录使用 PowerShell，先创建 32 字节的随机密钥文件。该命令会保留任何已有的同名密钥。

```powershell
$token = Join-Path $env:LOCALAPPDATA 'y-admin.key'
python -c "import secrets, sys; open(sys.argv[1], 'xb').write(secrets.token_bytes(32))" $token
$share = 'C:\path\to\shared-files'
$inbox = 'C:\path\to\inbox'
python main.py examples/remote_admin_server.y --arg=49031 "--arg=$token" --arg=--share "--arg=$share" "--arg=$inbox"
```

省略 `$inbox` 参数可关闭上传。可以在最后追加 `--arg=--viewer-key "--arg=$viewerToken"`，启用另一份 32 字节的只读密钥。只读客户端可浏览、预览、校验和下载共享文件，也可读取运行指标。上传、后台任务管理、审计和消息由操作者密钥授权。

服务端将操作号、结果码、处理字节数、耗时和 Unix 毫秒时间写到标准输出。重定向输出即可保留完整日志。远程 `audit` 返回最近 32 条记录，内容包含数字状态与时间。

## 命令行联调

在第二个终端先导出客户端 IR，随后直接运行命令。`info`、`health` 和任务命令输出可供脚本解析的 JSON。这里假设共享目录中有 `sample.png`，本机有用于上传的 `local.bin`。

```powershell
$token = Join-Path $env:LOCALAPPDATA 'y-admin.key'
python main.py examples/remote_admin_client.y --target ir -o output/remote-admin-client.ir
python main.py --from-ir output/remote-admin-client.ir --arg=49031 "--arg=$token" --arg=health
python main.py --from-ir output/remote-admin-client.ir --arg=49031 "--arg=$token" --arg=tree
python main.py --from-ir output/remote-admin-client.ir --arg=49031 "--arg=$token" --arg=info --arg=sample.png
python main.py --from-ir output/remote-admin-client.ir --arg=49031 "--arg=$token" --arg=check --arg=sample.png
python main.py --from-ir output/remote-admin-client.ir --arg=49031 "--arg=$token" --arg=get --arg=sample.png --arg=downloaded.png
python main.py --from-ir output/remote-admin-client.ir --arg=49031 "--arg=$token" --arg=put --arg=local.bin
```

`tree [DIR]` 返回目录中的文件和子目录，类型列为 `F` 或 `D`，与名称之间用制表符分隔。`tree docs` 可进入子目录。`info`、`check`、`preview`、`get` 和 `job-start` 可接收 `docs/report.txt` 这样的共享相对路径，目录深度最多 8 层。

`diagnostics` 返回累计请求、成功失败数和实际完成的收发字节数。`audit` 每行输出一条 JSON 记录。`preview PATH` 输出最多 240 个安全的 UTF-8 字符，适合快速查看文本。`note TEXT` 发送一条操作者消息并返回编号，`notes` 每行输出编号、Unix 毫秒时间和消息正文。最近 16 条消息保留在服务内存中。

也可用 `client --profile connections.tsv 研发工作区 tree` 选择一个已配置的连接。配置文件是 UTF-8 文本，每条连接包含名称、本机转发端口和密钥文件的绝对路径，三列用制表符分隔。以 `#` 开头的行是注释。文件中只保存密钥路径。桌面端可以从「连接配置」按钮载入同一个文件并切换连接。

`job-start NAME` 在服务端后台计算指定文件的 CRC32，`job-status` 查看当前任务，`job-cancel` 请求取消。任务结果保留到下一次启动任务。`state` 的值 `0` 到 `5` 依次表示空闲、运行中、完成、取消、失败和取消中。`bytes` 和 `total` 给出进度，完成后 `crc32` 给出校验值。

`list` 枚举共享目录根层的普通文件，每行一个名字。`list` 和 `tree` 每次最多返回 256 项，达到上限时保留已显示的内容，并以状态码 `3` 退出。以点开头的名称和链接不会出现在列表中。`get` 和 `put` 每次最多处理 8 MiB，通过长度和 CRC32 校验后才提交目标。上传由服务端命名，客户端输出收件编号。收件箱达到 16 项时，服务端拒绝新上传，操作者可移出旧文件后重试。

服务端可以交错处理两路 `get` 下载和一路 `put` 上传，一次等待监听连接、上传可读和下载可写状态。传输暂停时仍可查询状态。相应位置都在使用时，新的传输会收到忙碌提示。上传连接超过 5 秒未交付一个完整数据帧时，服务端中止这次上传并移除暂存文件。

服务端用同一等待机制读取请求及其路径或消息正文，保留已读片段。最多 8 条请求可以同时等候完整输入，每个输入阶段的时限为 5 秒。

原来的 `server PORT TOKEN_FILE SHARED_FILE IMAGE_FILE` 用法仍可搭配 `status`、`crc32`、`file OUTPUT`、`image OUTPUT` 四条命令。

## Windows 原生命令行

有 Zig 时可以构建独立的 Windows 命令行程序。原生程序按普通位置参数接收选项。

```powershell
python main.py examples/remote_admin_server.y --target native --cc zig -o output/remote-admin-server.exe
python main.py examples/remote_admin_client.y --target native --cc zig -o output/remote-admin-client.exe
.\output\remote-admin-server.exe 49031 $token --share $share $inbox
```

在另一个终端执行 `.\output\remote-admin-client.exe 49031 $token list`。其余子命令与 VM 版相同。

## 桌面联调

命令行连通后，使用支持 Tcl/Tk 的 Python 打开桌面客户端。端口和密钥路径会预填，并自动尝试刷新共享列表。

```powershell
python main.py examples/remote_admin_gui.y --arg=49031 "--arg=$token"
```

双击列表条目或选中后按回车，可进入对应文件夹或查看文件详情。下载和上传使用系统文件对话框。下载的 PNG 和 GIF 会在工作区显示缩略图。后台校验区显示进度，支持查询和取消。

工作台支持查询操作记录和发送值班消息。上传下载显示独立进度并可取消。以下命令使用 Windows 自带的控件、文件对话框和图像组件构建桌面版，启动时不打开控制台窗口。

```powershell
python main.py examples/remote_admin_gui.y --target x86_64-windows --windows-gui --gui-backend win32 --cc zig -o output/remote-admin-gui.exe
```

## 跨机器连接

在授权的远程主机上启动服务端。它监听 `127.0.0.1`。客户端用 SSH 本地端口转发访问，再用同一密钥验证请求。传输加密由 SSH 提供。

```powershell
ssh -N -L 127.0.0.1:49031:127.0.0.1:49031 account@host
```

## 自动验证

```powershell
python -X utf8 -m unittest -v tests.test_remote_admin
$env:Y_ADMIN_TEST_CC = 'zig'
python -X utf8 -m unittest -v tests.test_remote_admin
```

两个命令依次验证 VM 和原生版。测试启动独立服务端进程，通过命令行客户端查询和传输，另外验证错误密钥、非法名称、坏校验、中断和后台任务。
