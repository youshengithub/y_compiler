# 文本 IR 与主机服务

同一份文本 IR 可由 Python VM 执行，也可构建 x86-64 Windows PE 或 Linux ELF。
IR 里的整数、地址寄存器和内存单元均为有符号 64 位。内存占 100,000 个普通单元，
寄存器占负地址。指令索引从 0 开始，空行和 `//` 注释不占索引。

```sh
yc examples/terminal.y --target ir -o terminal.ir
yc terminal.ir --from-ir --target native -o terminal
yc terminal.ir --from-ir
```

`JMP`、`JPIF`、`JPNIF` 的操作数是相对当前指令的位移。写入 `EIP` 的 `MOV` 执行绝对跳转，
其他可写指令随后推进 `EIP`。负跳转目标、越界内存、除零和整数溢出都会给出指令位置。
`EXIT` 使用操作数的低 8 位作为退出状态。

`~2:@0.3` 以栈帧槽 2 保存的指针为数组基址，以槽 0 所指对象的字段 3 为下标。
局部、全局或对象数组也可使用这种下标形式。现有同对象短写 `@0:5:@3` 仍受支持。

带变量下标的直接数组地址可加正整数上界，例如 `$6:$0!4`。下标小于 0 或达到上界时终止执行。
`$6:$0!4*2` 会在下标通过检查后乘上比例 2，用于宽度为两个单元的元素。
`CHECKIDX index bound` 对计算出的下标执行同样的检查。数组形参仍通过基址传递。
`CLEAR address count` 将指定的普通内存单元清零，count 使用正整数立即数。

`FRAME` 从当前 `ESP` 开始保存调用者的 `ESP`、`EBP`、`EAX`、`EBX`、`EFG`、`ETP`，然后预留一个返回地址单元，并将 `ESP` 和 `ETP` 移到首个参数槽。参数入栈后，`CALL displacement` 写入返回地址、更新 `EBP` 并执行相对跳转。`RET` 恢复调用者的栈位置和栈帧，并保留 `EAX` 中的返回值。

## 主机服务约定

`SYS n` 使用立即数服务编号，顺序从 `memory[EBP]` 读取各参数，返回值写入 `EAX`。
地址参数使用 Y 内存单元索引，文本长度使用 Unicode 码点数。二进制文件和 TCP 的数组每个
单元存放一个 0 到 255 的字节。终端服务 26–28 接受普通内存和寄存器地址。输入写到 `EIP` 时，下一条指令从该值加一处执行。`src/ir.py` 的 `SYSTEM_ARITY` 定义参数个数，
`lib/` 中的具名函数和对象方法定义参数顺序与返回值。

| 服务编号 | 功能与接口 |
| --- | --- |
| 1–10 | 文件打开、二进制读写、关闭、刷新、定位、UTF-8 读写和路径类型，见 `file.y` |
| 11–15 | 目录打开、迭代、关闭、创建和删除空目录，见 `Directory` |
| 16–21 | 进程 ID、实时时钟、单调时钟、环境、休眠和系统类型，见 `system.y` |
| 22–23 | 参数个数和内容，见 `system.y` |
| 24–28 | 终端检测、当前路径、标准输入逐行和整数读取、批量文字输出 |
| 29–31 | 删除文件路径、替换目标文件和读取元数据，见 `File` 与 `FileInfo` |
| 32–44 | TCP 侦听、连接、收发、读写超时、地址与端口、半关闭，见 `net.y` |
| 45–47 | UDP 绑定、报文发送及报文接收，见 `udp.y` |
| 48–58 | 事件驱动的窗口、标签、按钮、文本框和复选框，见 `gui.y` |
| 59–63 | 列表行的追加、清空、查询选择、设置选择和读取，见 `ListBox` |
| 64–70 | 工作线程启动和合并，互斥锁创建、获取、释放和关闭 |
| 71–80 | 原子整数和信号量，见 `AtomicInt` 与 `Semaphore` |
| 81–91 | 整数 FIFO 与限时收发、互斥锁和信号量的限时等待，见 `thread.y` |
| 92 | 轮询线程是否结束并回收任务，见 `Thread.try_join` |
| 93–94 | 整数通道批量发送及非阻塞批量接收，见 `IntChannel` |
| 95–99 | 多阶段屏障的创建、等待、复位、取消和关闭，见 `Barrier` |
| 100 | 单次 TCP 接收及其等待时限，见 `TcpStream.receive_for` |
| 101 | 原子更新 GUI 进度值和最大值，见 `ProgressBar.set_range` |
| 102 | 原子比较交换和旧值回报，见 `AtomicInt.compare_exchange` |
| 103–105 | 记录式通道，完整入队、非阻塞取出和限时取出，见 `BytePipe` |
| 106 | GUI 事件等待，见 `Window.wait_for` |
| 107 | 数字 IP 地址的限时 TCP 连接，见 `TcpStream.connect_for` |
| 108 | 启用或禁用输入控件，见 `Button`、`TextField` 和 `CheckBox` |
| 109 | 工作线程限时合并，见 `Thread.join_for` |
| 110 | 设置窗口的输入框焦点，见 `TextField.focus` |
| 111 | 同步已打开的可写文件，见 `File.sync` |
| 112 | 复制经验证的整数单元区间，支持重叠，见 `array_move` |
| 113 | 本地打开或保存文件对话框，见 `Window.pick_file` |
| 114 | 读取本机 PNG 或 GIF 缩略图，见 `ImageView.load` |
| 115 | 用一段字节更新反射 CRC32 的内部状态，见 `Crc32.update` |
| 116 | 检查源区间的单元都为字节后复制，支持重叠，见 `array_copy_bytes` |
| 117 | Windows 原生窗口协助接口，经 `lib/desktop.y` 调用。Windows 原生后端支持，VM 和其他平台返回 `-1` |
| 118 | 线程私有的动态字节缓冲区，见 `lib/byte_buffer.y` |
| 119 | 按一个时限等待多个套接字的可读或可写状态，见 `net_wait` |
| 120 | 在线程私有的字节缓冲区与已打开文件之间直接传输，见 `ByteBuffer.append_file` 和 `ByteBuffer.write_file` |
| 121 | 在线程私有的字节缓冲区与已连接的 TCP 流间直接传输，见 `ByteBuffer.append_socket` 和 `ByteBuffer.send_socket` |
| 122 | 切换已连接 TCP 流的阻塞模式，见 `TcpStream.set_nonblocking` |
| 123 | 为列表添加双击或回车激活事件，见 `ListBox.on_activate` |

`ByteBuffer.open(capacity)` 预留容量，逻辑长度从 0 开始。`append(data,count)` 可增长长度，`resize(size)` 扩展的部分用零填充。`read(offset,data,count)` 和 `write(offset,data,count)` 使用当前长度检查范围。每个缓冲区最多 256 MiB。句柄由创建它的线程使用，使用完调用 `close()`。

`ByteBuffer.crc32(offset,count)` 直接计算指定字节区间，空区间返回 0。`append_file(handle,count)` 从文件当前位置最多追加 count 字节，只增长实际读取的长度。`write_file(handle,offset,count)` 把缓冲区指定区间写向文件当前位置。两者返回实际传输字节数，失败返回 -1。

`ByteBuffer.append_buffer(source,offset,count)` 在当前线程的缓冲区之间追加字节，也允许追加自身已有的区间。帧流的 `receive_buffer_until` 只追加已完整收到的负载。超时或容量不足时，帧流保留接收进度，输出缓冲区及其报告长度保持原值。

`Crc32.update_buffer(handle,offset,count)` 将打包字节累加进当前校验值，可以和整数数组版 `update` 混用。出错时保留旧的校验状态。`FramedTcpStream.prepare_buffer` 读取指定缓冲区区间排队待发送的帧。`release` 只在帧之间移交套接字，并释放帧流的接收与发送缓冲区。

`NCALL name count` 调用构建时链接的原生符号 `y_ext_name`。C 适配函数接收由 `count` 个有符号 64 位单元组成的参数区和参数个数，返回一个有符号 64 位值。参数区在调用期间有效，适配函数通过只读指针读取。数据指针和结构体传递需要由适配文件处理。

普通线程会继承一份启动时的 Y 内存副本，可共享主机同步对象的句柄。
文件、目录和 TCP 套接字句柄归打开它们的线程所有。GUI 和 stdin 由主线程使用。
可用 `--native-debug` 生成原生行表，
用 `--debug-symbols` 或 `--backtrace-on-error` 调试 VM 及工作线程。
启用 `--native-debug` 后，原生运行时错误还会显示对应的源码文件和行号。

调试导出的可选 `// y-array SCOPE NAME SLOT direct|ref DIM...` 注释描述数组维度。
直接数组从槽位开始，数组形参的槽位保存基址。注释不占 IR 指令索引。
`// y-variable SCOPE NAME SLOT ref` 表示该槽保存数值引用的地址。调试器解引用后显示实际变量值。
`// y-block START END DEPTH NAME SLOT [direct DIM...]` 描述块内变量。其范围为左闭右开的指令区间。

服务编号可随预览版增加。旧版编译器会在读取含未知服务编号的 IR 时报告错误。
