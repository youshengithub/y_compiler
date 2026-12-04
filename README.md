# y_compiler

Y 是一门 C 风格的实验语言。编译器接受 Y 源码或文本 IR，并生成可直接运行的 x86-64 Windows 控制台程序或 Linux ELF 程序。也可以用自带的 Python VM 执行 IR。

## 安装与快速开始

需要 Python 3.11 或更新版本。在仓库目录中安装 CLI：

```sh
python -m pip install .
yc --version
yc examples/terminal.y
```

也可在源码目录用 `python main.py` 替代 `yc`。仅运行 VM 或导出 IR 时只需要 Python。生成原生程序还需要 Zig，或适用于目标平台的 GCC/Clang 工具链。跨平台构建建议使用 Zig 并显式传入 `--cc zig`。构建后，目标程序运行时无需 Python 或 Zig。

```sh
# 从 Y 源码导出 IR
yc examples/terminal.y --target ir -o output/terminal.ir

# 从同一个 IR 生成两种可执行文件
yc --from-ir output/terminal.ir --target x86_64-windows --cc zig -o output/terminal.exe
yc --from-ir output/terminal.ir --target x86_64-linux --cc zig -o output/terminal

# 检查原生后端生成的 C 代码
yc --from-ir output/terminal.ir --target c -o output/terminal.c

# 在当前平台构建，可直接输入 Y 源码
yc examples/number.y --target native --cc zig
```

Windows PowerShell 中运行 `.\output\terminal.exe`，Linux 中运行 `./output/terminal`。两个程序都可接受终端输入和重定向的 UTF-8 输入。可以用 `Y_CC` 环境变量固定工具链，或传入 `--cc /path/to/zig`。Zig 的 Linux 命令行构建使用静态 musl，使用 GUI 的程序采用动态链接。使用本机 GCC/Clang 时，运行环境遵循该工具链的 libc 要求。

从 Windows 复制 Linux 产物后，若执行权限未保留，可在 Linux 上运行 `chmod +x output/terminal`。

## 编译器与运行时

| 环节 | 入口与职责 |
| --- | --- |
| CLI | `main.py` 调用 `src/cli.py`，负责选择输入、目标格式、构建缓存和调试模式。 |
| 源码前端 | `src/preprocesser.py` 展开包含文件和宏，`src/Construct_tree.py` 按 `src/Config.txt` 解析语法，`src/Compile_tree.py` 生成指令。 |
| IR | `src/postprocesser.py` 解析函数地址并执行安全的常量折叠。`src/ir.py` 统一校验指令、寻址和调试注释。 |
| 参考 VM | `src/runner.py` 执行 IR 并处理调试命令。`src/system.py` 与 `src/concurrency.py` 提供文件、网络和线程。 |
| 原生后端 | `src/native.py` 将 IR 降级为 C 并调用目标工具链。`src/native_runtime.c` 提供基础运行时，文件、并发、GUI 和网络按 IR 所需服务参与链接。 |
| 标准库 | `lib/` 提供面向对象接口。Python VM 和原生后端共同使用 [IR ABI](docs/IR_ABI.md) 所定义的 `SYS` 调用约定。 |

[远程管理工作区](docs/REMOTE_ADMIN.md) 用 Y 编写客户端和服务端，提供命令行和桌面两种入口。支持浏览共享文件、校验上传下载、查询服务状态和管理后台 CRC32 任务。

## 系统库

| 头文件 | 接口 |
| --- | --- |
| `stdio.y` | `print_char`、`print_int`、`println_int`、`print_str`、`print_bool`、`println`、`read_char`、`read_line`、`read_int`、`try_read_int`、`print_error_char`、`print_error_int`、`print_error`、`flush_stdout` |
| `process.y` | `exit_process(status)`，返回状态值的低 8 位 |
| `file.y` | `File`、`FileInfo`、`Directory` 和文件系统函数，文件支持 `flush()` 和 `sync()` |
| `atomic_file.y` | 同目录暂存、提交和撤销文件更新 |
| `path.y` | 在调用者的 Unicode 缓冲区中拼接单个文件名 |
| `utc_time.y` | `UtcDateTime` UTC 日历和 Unix 毫秒互转 |
| `string_map.y` | `StringIntMap` 定长容量的 Unicode 键与整数值映射 |
| `matcher.y` | `StringMatcher` 复用预处理的 Unicode 子串模式 |
| `buffered_file.y` | `BufferedFileReader` 有缓冲的字节查看、读取与定位 |
| `csv.y` | `CsvReader` 流式读取 UTF-8 CSV 字段 |
| `csv_writer.y` | `CsvWriter` 写入 CSV 并原子替换文件 |
| `file_search.y` | `FileSearch` 后台目录搜索、结果轮询与取消 |
| `system.y` | `process_id()`、`unix_millis()`、`monotonic_millis()` |
| `int_heap.y` | `StablePriorityQueue` 优先级相同的元素按入队顺序取出 |
| `bit_set.y` | `BitSet` 压缩整数集合，支持成员翻转及查找下一个已用或空闲位置 |
| `union_find.y` | `DisjointSet` 按集合大小合并并压缩路径 |
| `cli_table.y` | `TextColumns` 按 Unicode 码点填充文本列 |
| `algorithm.y` | `sort_ints`、`lower_bound`、`upper_bound`、`binary_search`、`IntVector`（有序范围和去重）、`IntQueue`、`IntMaxHeap` |
| `map.y` | `IntMap` 整数键值表 |
| `base64.y` | 标准 Base64 编解码、严格填充和原地转换 |
| `url_codec.y` | `UrlComponentCodec` 支持 Unicode 的 URL 组件编解码 |
| `path_object.y` | `HostPath` 保存路径、附加文件名和查询类型 |
| `stopwatch.y` | `Stopwatch` 与 `Deadline` 单调时钟计时 |
| `delimited_text.y` | `TextSplitter` 按 Unicode 码点分割并保留空字段 |
| `text_line.y` | `TextLineReader` 逐行读取 Unicode 文本、单词及定点数字 |
| `arguments.y` | `ArgumentReader` 读取长短选项及位置参数 |
| `byte_file.y` | `BufferedAtomicWriter` 有缓冲的原子文件写入，`sync()` 同步暂存内容，`commit()` 替换目标 |
| `record_buffer.y` | `BinaryRecord` 长度前缀与 CRC32 校验 |
| `hex.y` | 十六进制编解码，支持大小写和原地转换 |
| `file_copy.y` | `FileCopy` 分块复制、可取消与原子替换 |
| `byte_cursor.y` | `ByteCursor` 借用缓冲区，读取字节序整数、变长整数及 UTF-8 |
| `event_log.y` | `EventLogWriter` 和 `EventLogReader` 流式事件读取、CRC32 和原子写入 |
| `binary.y` | `BinaryBuffer` 定长整数的字节编解码 |
| `byte_buffer.y` | `ByteBuffer` 可动态增长的连续字节存储 |
| `utf8_file.y` | `Utf8FileReader` 缓冲式 UTF-8 字符、文本行读取和按字节定位 |
| `utf8.y` | 严格的 UTF-8 与 Unicode 码点转换 |
| `text_builder.y` | `StringBuilder` 文本拼接与整数格式化 |
| `json.y` | `JsonReader` 对象、数组、标量和字段名的逐事件解析 |
| `json_writer.y` | `JsonWriter` 构建有界 JSON 文本 |
| `checksum.y` | `Crc32` 流式文件校验 |
| `file_checksum.y` | `crc32_file(path, length, limit)` 读取文件并返回 CRC32，`-1` 表示失败，传入 `limit=-1` 表示读到 EOF |
| `net.y` | `TcpStream`、`TcpListener`、`tcp_*` 句柄函数和多套接字等待 `net_wait` |
| `endpoint.y` | `SocketEndpoint` 拆分和格式化主机与端口，支持方括号 IPv6 格式，参见 [TCP 端点示例](examples/tcp_endpoint.y)，用 `--arg=6` 运行 IPv6 回环 |
| `framed_tcp.y` | `FramedTcpStream` 有界 TCP 消息及超时恢复 |
| `udp.y` | `UdpSocket` 绑定、单报文收发与来源端点 |
| `string.y`、`array.y`、`math.y` | 字符数组、整数数组和整数运算的常用函数，`array_move` 支持重叠区间 |
| `decimal.y` | 有符号 64 位定点小数的精确解析和格式化 |
| `terminal.y` | 面向对象的终端输入和输出 |
| `gui.y` | `Window`、`Label`、`Button`、`TextField`、`CheckBox` |
| `latch.y` | `CountDownLatch` 一次性阶段完成通知 |
| `byte_pipe.y` | `BytePipe` 多线程之间传输可变长字节消息 |
| `thread.y` | `Thread`、`Mutex`、`Semaphore`、`AtomicInt`、`IntChannel` |
| `thread_group.y` | `ThreadGroup` 批量提交线程，按提交顺序查询结果，支持共享等待时限，参见 [线程批量求和示例](examples/thread_group_sum.y) |
| `stdlib.y` | 引入 `stdio.y`、`math.y`、`string.y`、`array.y`、`process.y` |

`read_char()` 返回 Unicode 码点，EOF 返回 `-1`，CRLF 和单个 CR 都归一化为 LF。`read_line(buf, capacity)` 读取一整行，最多存入 `capacity - 1` 个码点，最后存入零。缓冲区的实际元素数应至少等于 `capacity`。返回存入的码点数，无数据可读时返回 `-1`。

`try_read_line(buf, capacity, size)` 区分完整行（1）、已消费其余输入的截断行（0）、EOF（-1）和无效的输出缓冲参数（-2）。完整或截断时将保存的码点数写到 `size[0]`。缓冲参数无效时保留输入和两个输出。

`Terminal.init(STREAM_STDOUT)` 或 `Terminal.init(STREAM_STDERR)` 选择输出流。
同一对象可打印码点、整数和文本，也可从 stdin 读取字符、整行或整数。

`int_to_str(n, buf)` 可格式化全部 64 位有符号整数，缓冲区提供 21 个元素。
`int_to_str_checked(n, buf, capacity)` 在容量不足时返回 -1，保留缓冲区原值。
`strcat(a, b, a_max, b_max)` 将写入限制在 `a_max` 范围内，并在容量大于 0 时补零。
字符串初始化会为结尾的零保留存储空间。
`string_find(text, count, pattern, pattern_count)` 按码点查找首个匹配的位置。
空模式返回 0，找不到或长度参数无效时返回 -1，模式最多可含 256 个码点。

`try_read_int(dest)` 读取一个由 ASCII 空白分隔的十进制有符号 64 位整数。成功时写入 `dest[0]` 并返回 `1`。输入非法或超出范围时返回 `0`，EOF 返回 `-1`。两种失败都保留原值。无效输出地址返回 `0` 并保留输入。已有的 `read_int()` 提供宽松的兼容读取。

`print_error` 系列写入 stderr，可与 stdout 单独重定向。Windows 控制台直接读写 Unicode，重定向时使用 UTF-8。Linux 终端和管道使用 UTF-8。参见 [问候示例](examples/terminal.y) 和 [整数读写示例](examples/number.y)。

原生程序批量写文件或管道时，可以设置 `Y_BUFFER_STDOUT=1` 启用 stdout 缓冲。读取 stdin、写入 stderr 或退出前会刷新 stdout。交互程序也可在继续计算前调用 `flush_stdout()`。终端输出、stderr 和 Python VM 保持逐次刷新。

`File` 用 `init()` 初始化。用 `open(path, length, mode)` 打开，路径为 Unicode
码点数组，长度不含终止符。支持 `FILE_READ`、`FILE_WRITE` 和 `FILE_APPEND`。
`FILE_UPDATE` 保留已有文件的内容并允许读写，`FILE_REPLACE` 创建或截断文件并允许读写。
`FILE_CREATE_NEW` 独占创建新文件，允许读写。已有同名路径时返回错误，保留原文件内容。
`FILE_READ_REGULAR` 只读打开普通文件。若最后一个路径分量是符号链接、重解析点或其他非普通文件，打开失败。
`read` 和 `write` 接受整数数组及字节数，每个元素存一个 0 到 255 的字节。
字节数不得超过数组的实际容量。
它们返回实际读写数，读到文件结尾返回 0。`seek(offset, origin)` 返回新的字节位置，
起点用 `SEEK_START`、`SEEK_CURRENT` 或 `SEEK_END`。`open`、`flush`、`close`
成功时返回 0。失败返回 -1。用完后调用 `close()`。
`tell()` 返回当前位置，`size()` 查询可定位文件的大小并恢复读取位置。
`write_text(text, count)` 将 Unicode 码点编码为 UTF-8，返回写入字节数。无效
码点使整个调用返回 -1。`read_char()` 返回一个 UTF-8 码点，EOF 返回 -1，
无效编码返回 -2，文件未打开或读取出错返回 -3。文件中的 NUL 和换行按原始码点读取。

`unix_millis()` 返回 Unix 纪元以来的毫秒数。`monotonic_millis()` 用于测量间隔，
两次读数相减得到毫秒数。
`get_environment(name, length, value, capacity)` 读取环境变量并返回保存的码点数。
变量不存在或参数无效返回 -1，容量不足返回 -2，两种情况下均保留原缓冲。
`sleep_millis(milliseconds)` 暂停当前程序。`host_platform()` 返回 1 表示 Windows，
返回 2 表示 Linux，在其他 VM 宿主上返回 0。
`args_count()` 返回程序的参数数量，`read_arg(index, value, capacity)` 将相应参数
写入码点数组，索引从 0 开始。写入成功返回码点数，越界返回 -1，缓冲不足返回 -2。
原生程序直接接收命令行参数，VM 可重复使用 `--arg=VALUE`。
例如 `yc examples/file_stats.y --arg=README.md` 输出输入文件的字节数和 LF 数量。

`pow_int` 使用平方求幂。`gcd` 和 `lcm` 返回非负结果，
`isqrt` 返回向下取整的整数平方根。超出有符号 64 位范围的结果由运行时报告溢出。
`parse_fixed(text, count, scale, result)` 按 0 至 18 位小数精确缩放。
返回 1 时写入有符号 64 位结果，语法无效、溢出或需要舍入时返回 0 并保留结果。
`format_fixed` 按同一位数生成十进制文本，容量包含末尾零。

`sort_ints(data, count)` 使用原地堆排序。`lower_bound(data, count, value)` 在有序
数组中查找第一个不小于目标值的位置。`binary_search` 返回第一个匹配位置，未找到
时返回 -1。`IntVector` 用 `init()` 初始化，容量为 256，支持 `push`、`length`、
`at(index, result)`、`sort` 和 `find_sorted`。`push` 与 `at` 成功返回 1，
超出容量或索引范围返回 0。
`IntQueue` 是容量为 256 的先进先出队列，支持 `init`、`length`、`push`、
`peek(result)` 和 `pop(result)`。读写成功返回 1，队列满或空时返回 0。

`IntMaxHeap` 是容量为 256 的整数优先队列。调用 `push` 插入，`peek` 查看最大值，
`pop` 删除并返回最大值。插入和删除的复杂度为 O(log n)。

`file_path_kind(path, length)` 查询路径是否指向文件、目录或其他对象。
路径不存在时返回 `PATH_MISSING`，参数无效或查询失败时返回 -1。
`FileInfo.read_path(path, length)` 查询条目本身，成功返回 1，缺失返回 0，出错返回 -1。
成功后可读取 `kind()`、`size()`、`modified_millis()`。普通文件的大小以字节计，
其它条目的大小为 0。修改时间使用 Unix 毫秒。查询缺失或失败时保留对象上次读到的记录。

文件对象的 `try_read_line(buffer, capacity, size)` 逐行读取 UTF-8，支持 LF 和 CRLF。
返回 1 表示读到一行，0 表示截断并已跳过该行的剩余部分，-1 表示 EOF，
-2 表示容量无效，-3 表示 UTF-8 无效，-4 表示读取错误。
`size[0]` 保存已复制的码点数，可用它读取包含 NUL 的内容。

`TcpStream` 和 `TcpListener` 用 `init()` 初始化。连接和监听接受数字 IPv4
或 IPv6 地址的码点数组、地址字符数和端口。服务端可用端口 0 让操作系统选择端口，并通过
`local_port()` 查询。`TcpListener.accept()` 返回会话句柄，传给
`TcpStream.adopt(handle)` 后由流负责关闭。发送和接收使用每个元素一个字节的
整数数组，返回实际处理数。接收返回 0 表示对端关闭，操作失败返回 -1。
TCP 接口为阻塞式，应用需处理部分发送和接收，并显式调用 `close()`。
`TcpStream.set_read_timeout(milliseconds)` 为接收设置时限。超时返回 -2，
调用者可以继续读取。将时限设为 0 可恢复无时限读取。
`TcpListener.set_accept_timeout(milliseconds)` 同样控制等待连接的时限。
`TcpStream.read_exact(data, count, received)` 读到指定字节数时返回 1，提前 EOF 返回 0，
超时返回 -2，其他错误返回 -1。`received[0]` 保存已读取的字节数。
`TcpStream.set_write_timeout(milliseconds)` 设置单次发送的时限，0 恢复无时限发送。
`TcpStream.send_all(data, count)` 循环发送，成功时返回完整字节数，超时返回 -2，
其他错误返回 -1。发送中断时对端可能已接收部分数据。
`local_endpoint` 和 `peer_endpoint` 返回数字 IPv4 或 IPv6 地址及端口。
结果地址以零结束，容量不足时返回 -2 并保留调用者的两个输出缓冲区。
如果中途出错，对端可能已经收到前缀。
`TcpStream.shutdown_write()` 结束发送方向，仍可接收对端的响应。成功返回 0，失败返回 -1。
`TcpStream.connect_host(name, length, port)` 先解析 ASCII 主机名，再尝试解析出的
IPv4 和 IPv6 地址。国际化域名需提供已编码的 ASCII 形式。

`TcpStream.connect_for(address, length, port, milliseconds)` 对数字 IPv4 或 IPv6 地址限时连接。时限为正整数毫秒，超时返回 -2。
`TcpStream.receive_for` 为本次接收单独设定时限，0 立即轮询。
`read_exact_for` 对全部字节共用一个单调时钟预算，并汇报已接收字节数。
这两个接口保留流原有的默认读取时限。

`FramedTcpStream` 在 TCP 上使用四字节大端长度头，帧内容最多 4096 字节。
`receive_frame_for` 对帧头和负载共用一个时限。超时后重试会继续读取已开始的帧。

`net_wait(handles, interests, events, count, milliseconds)` 一次等待最多 64 个套接字。兴趣标志可用 `NET_READ`、`NET_WRITE` 或两者的组合，监听套接字使用 `NET_READ`。兴趣为 0 的位置不用填写句柄。返回该次就绪的位置数，超时返回 0，出错返回 -1 并保留 `events`。输出数组与两个输入数组分别存放。毫秒数为 0 时立即检查。

`ByteBuffer.append_socket(socket,count,milliseconds)` 和 `send_socket(socket,offset,count)` 在已连接的 TCP 流与缓冲区间直接读写，一次至多 64 KiB。返回实际收发的字节数，接收返回 0 表示到达 EOF 或请求长度为 0。-2 表示超时，-1 表示参数无效或 I/O 失败。接收的毫秒数为 -1 时使用套接字的默认时限，为 0 时立即检查。

`TcpStream.set_nonblocking(1)` 让暂时无法完成的收发返回 -2，可与 `net_wait` 配合继续处理同一连接。传入 0 可恢复阻塞模式。显式调用 `receive_for` 时仍使用其等待时限。
`send_frame` 返回 1 表示发送完成，超时后可用 `flush_frame` 继续。
也可以用 `prepare_frame` 先复制待发送内容，再调用 `flush_frame`。
`receive_frame(data, capacity, size)` 成功返回 1 并写入字节数，正常 EOF 返回 0。
超时返回 -2 并保留已接收部分，容量不足返回 -3 并保留完整帧供重试。
超限长度和截断帧返回 -4。
`yc examples/tcp_json_loopback.y` 演示工作线程通过有界 TCP 帧交换 UTF-8 JSON。

`UdpSocket` 在 `init()` 后调用 `bind(address, length, port)`，端口 0 表示由系统选取。
`send_to` 发送单个 UDP 报文。`receive_from(data, capacity, address, address_capacity, port)`
一次接收一个报文，返回字节数（包括 0 字节报文），同时给出以零结束的数字源地址和端口。
三个输出区域应互不重叠。缓冲区不足返回 `UDP_SHORT_BUFFER`，该报文会被消费，输出保持原值。
读写时限用毫秒设置，超时返回 `UDP_TIMEOUT`，其余错误返回 -1。收发结束时调用 `close()`。
可运行 `yc examples/udp_loopback.y` 验证本机 UDP 收发。


`IntMap` 存储最多 256 个有符号整数键和整数值。调用 `init()` 初始化或清空表。
`put(key, value)` 返回 1（新键）、0（更新）、-1（表满）。`get(key, result)` 返回 1 并写入
值，缺失时返回 0 且保留输出参数。`remove(key)`、`contains(key)` 返回 0 或 1，
`size()` 返回当前键数。

`BufferedFileReader` 通过 `open(path, length)` 打开文件。
`peek()` 查看字节，`get()` 读取它。返回 0 至 255 表示字节，-2 表示 EOF，-1 表示错误。
`read(buffer, count)` 批量读取，`tell()` 和 `seek(offset, origin)` 使用尚未消费的逻辑位置。

`CsvReader.next(output, capacity, length)` 每次返回一个 Unicode 字段，`row_ended()` 表示它是该行最后一项。
支持双引号、双引号转义、引号内的换行及 CR、LF、CRLF 行分隔。单字段上限为 1024 字节。
短缓冲返回 `CSV_SHORT_BUFFER`，待取字段留给下次调用。语法或 UTF-8 出错时，后续读取返回同一错误。

`CsvWriter` 用 `begin(path, length)` 创建暂存文件。使用 `write_field(points, count)` 和 `end_row()` 写入字段和行。
`commit()` 完成当前行并替换目标文件。`abort()` 丢弃暂存。字段超过 1024 个 UTF-8 字节或含无效码点时，现有行保持可写。

`CsvReader.open_with_bom` 在文件开头跳过一个 UTF-8 BOM，`CsvWriter.begin_with_bom` 写入 BOM。
`csv_group_counts.y` 可读取带 BOM 的 CSV。传入第四个参数 `--bom` 时也会写出 BOM。

`UtcDateTime` 在公历 0001 至 9999 年之间转换 Unix 毫秒和 UTC 日期。
`parse` 接受尾缀为 `Z` 的日期时间，支持整秒或 1 至 3 位小数。`format` 固定输出毫秒。

`BinaryBuffer` 提供 1024 字节的固定容量缓冲区。用 `write_int(value, width, order)` 依次写入，
用 `read_int(width, order, result)` 从独立读游标解码。宽度 1 至 7 使用无符号格式，宽度 8
使用有符号 64 位格式。两种方法成功返回 1，空间或数据不足返回 0，参数无效返回 -1。
`BYTE_ORDER_BIG` 和 `BYTE_ORDER_LITTLE` 指定字节顺序。`assign` 导入外部字节序列，
`copy_to` 拷出当前全部内容，适用于文件或网络对象使用的字节数组。
`utf8_encode` 和 `utf8_decode` 在字节数组与 Unicode 码点数组之间转换。
成功时返回写入长度，保留文本中的零码点。非法输入返回 -1，容量不足返回 -2。
失败时输出原样保留。可传入同一缓冲区原地转换。
`BinaryBuffer.write_utf8` 将 Unicode 码点追加为 UTF-8，返回字节数。
`read_utf8(byte_count, output, capacity)` 解码指定字节数，成功后才推进读游标。
`yc examples/udp_unicode.y` 演示带版本和长度的 Unicode 报文。

`StringBuilder` 支持逐段拼接最多 1023 个 Unicode 码点。
可用 `append`、`append_char`、`append_int` 添加文本、单个码点或有符号整数。
`truncate` 缩短内容，`copy_to` 复制内容并在末尾补零，容量包含末尾零。

`Crc32` 调用 `init()` 初始化，`update(data, count)` 顺序加入最多 2048 个字节的分块。
`digest()` 返回当前 CRC-32 值，`reset()` 可开始下一次计算。
`yc examples/file_crc32.y --arg=PATH` 可校验一个文件。

`JsonReader.init(text, count)` 接收至多 4096 个 Unicode 码点。`next()` 逐个返回
`JSON_OBJECT`、`JSON_KEY`、`JSON_STRING`、`JSON_NUMBER` 等事件，嵌套深度上限为 64。
将迭代读到 `JSON_END` 才完成整个文档的验证。语法错误时返回 `JSON_ERROR`，
用 `error_index()` 读取从零开始的码点下标。`copy_text` 返回解码后的键或字符串，
也可返回数值的原始文本。`read_i64` 对整数返回 1，对小数、指数和超出 64 位的整数返回 0。

`JsonWriter` 用 `begin_object`、`key`、`write_string`、`write_i64`、`write_boolean`、
`write_null` 和对应的结束方法构建文档。数组可用 `begin_array` 与 `end_array`。
构建操作成功返回 0，调用顺序或数据无效返回 -1，超出容量或深度返回 -2。
文本最多 1023 个码点。写入会预留关闭各层容器所需的空间。
完成根值后，调用 `copy_to` 取出完整文档。
`JsonReader.read_fixed(scale, result)` 精确读取带小数或指数的数值。
使用 `JsonWriter.write_fixed(value, scale)` 写出相同定点格式，位数从 0 到 18。





可运行 `yc examples/collections.y` 查看排序和搜索，运行
`yc examples/tcp_loopback.y` 查看进程内回环收发。

目录可用 `Directory.open(path, length)` 打开，再调用 `read(name, capacity, kind)`。
返回正数时得到文件名的 Unicode 码点数及类型，0 表示到达末尾。容量不足返回 -2，
随后可用更大缓冲区重试当前目录项。`create` 创建单级目录，`remove_empty` 删除空目录。
完整路径可以包含中文和 emoji。
`File.remove_path(path, length)` 删除文件。`replace_path(source, source_length, destination, destination_length)`
在同一文件系统中移动源文件，并替换已有的目标文件。两者成功返回 0，出错返回 -1。
操作前应关闭应用持有的文件句柄。

`AtomicFile` 用 `begin(path, length)` 独占创建同目录暂存文件，接着用 `write` 或
`write_text` 追加内容。调用 `commit()` 关闭暂存文件并替换目标。若替换失败，可再次
调用 `commit()`，也可用 `abort()` 删除暂存文件。暂存文件关闭后，写入方法返回 -1。

`path_append_component(path, length, capacity, name, count)` 拼接一个目录项。
容量包含末尾零，成功返回新长度，非法目录项返回 -1，容量不足返回 -2。
错误时保留原路径，并保留根路径以及 Windows 驱动器相对路径的语义。
`FileSearch` 每次 `open()` 可启动一次 `scan(root, length, pattern, count)`。在工作线程运行
`scan`，主线程通过 `try_next(path, capacity)` 接收完整的匹配路径。它在路径末尾补零，
返回正数是路径长度，`FILE_SEARCH_WAIT` 说明暂未收到结果，0 表示结果已读完。
`FILE_SEARCH_SHORT` 保留当前结果，可换更大的缓冲区重试。主线程可调用 `cancel()`，
再回收工作线程并关闭搜索。扫描只访问枚举时识别为目录的项，按文件名中的 Unicode
子串查找普通文件。空子串匹配所有普通文件。路径缓冲区最大 1024 个码点位置（含末尾零）。
`scan` 返回 0（完成）、1（已取消）、2（结果不完整）或 -1（无法启动或打开根目录）。
路径过长、子目录不可访问或深度超过 32 层时记录为结果不完整。
命令行示例 `yc examples/find_files.y --arg=lib --arg=search`。


## 窗口和 GUI 控件

`gui.y` 提供 `Window`、`Label`、`Button`、`TextField`、`CheckBox` 和 `ListBox`。对象用 `init()` 初始化。用
`Window.open` 创建窗口，控件通过 `window.id()` 连接到窗口，按钮携带应用指定的正整数事件编号。
`poll()` 返回待处理事件或 0，`wait()` 等待事件。窗口被系统关闭时返回 `GUI_CLOSED`。
`set_text()` 可以更新控件文字，`Button.invoke()` 可用来触发按钮事件。
`TextField` 可以在回车时提交正整数事件。用 `read(buffer, capacity)` 读取输入的 Unicode 码点，
缓冲区不足时返回 -2 并保留旧内容。
`TextField.focus()` 指定窗口接收键盘输入时使用的输入框。已禁用或未挂载的输入框返回 `GUI_ERROR`。
`CheckBox` 支持查询和更新勾选状态，点击时可向窗口发送事件。
`ListBox` 提供横向和纵向滚动。用 `attach(window.id(), event)` 订阅选择事件，0 可禁用事件。
`append(text, length)` 返回零起始行号，`clear()` 删除所有行。`selected()` 返回行号，
没有选中项时返回 -2。`select(index)` 设置当前行。`read(index, buffer, capacity)` 返回 Unicode
码点数并补零。容量不足返回 -2，保留输出缓冲区，无效行号返回 -1。
`on_activate(event)` 单独订阅已选行的回车和有效行的双击，传入 0 可以解除绑定。
`Window.wait_for(milliseconds)` 等待窗口事件，超时返回 `GUI_NONE`。0 立即处理已就绪事件。
`Button`、`CheckBox` 和 `TextField` 支持 `set_enabled(0)` 暂停用户输入，以及 `set_enabled(1)` 恢复。
`Panel.attach(parent, direction)` 创建可嵌套的布局容器。用 `GUI_HORIZONTAL` 横向排列或用 `GUI_VERTICAL` 纵向排列。
把 `Panel.id()` 传给子控件的 `attach`。事件仍由所属窗口接收，关闭容器会释放其中的控件。
`ProgressBar` 支持有边界的整数进度。用 `attach(window, maximum)` 创建，用 `set(value)` 或 `advance(delta)` 更新。
`examples/gui_find_files.y` 将文件搜索放在工作线程，窗口可继续接收输入、取消搜索和关闭。
它显示匹配数和前 500 条路径。点击结果会将该路径输出到终端。可选的两个程序参数是初始目录和文件名子串。窗口无法开启时，程序通过 stderr 提示使用命令行示例。


```sh
yc examples/gui_button.y --target native -o gui_button
./gui_button
```

Linux 原生 GUI 需要可用的 X11 显示和 Tcl/Tk 8.6 运行库。GUI 原生程序使用动态链接。
Windows 原生目标可以使用 `--gui-backend win32` 直接创建 Windows 控件和文件对话框，并使用 Windows 自带的图像组件预览图片。默认后端 `tk` 使用 Tcl/Tk 8.6 的 x64 `tcl86t.dll`、`tk86t.dll` 和配套脚本。
VM 使用 Python 的 `tkinter`。GUI 对象创建失败返回 `GUI_ERROR`。
[后台计算例子](examples/gui_worker.y) 在界面线程轮询按钮，并通过整数通道接收工作线程的结果。

## 工作线程和同步

`thread.y` 的 `Thread.start(&function, argument)` 启动执行 Y 函数的线程。先定义
`int function(int argument)`，然后传入它的地址。`join(result)` 等待线程并读取返回值。
创建和正常合并返回 0，线程运行错误的合并返回 -2，结果数组保持原值。
`try_join(result)` 在任务运行时返回 1 并保留结果，任务结束后按 `join` 的规则回收。
`join_for(result, milliseconds)` 阻塞等待至时限。超时返回 1，保留任务句柄和结果，可继续等待。0 毫秒等同于轮询。参见 [限时合并示例](examples/thread_join_deadline.y)。
`ThreadGroup.wait_for` 在一次调用中共享同一个时限。通过 `status(index)` 查询尚待回收、完成或故障，通过 `result(index, buffer)` 取得已回收的结果。

每个工作线程有独立的 Y 内存，启动时复制当前内存。主线程可通过 `Mutex`、`AtomicInt`
和 `Semaphore` 与工作线程共享同步状态，建议在线程启动前初始化共享对象。工作线程默认
可以计算、使用同步对象、读写文件与遍历目录、读取进程和时钟信息、休眠及输出。
文件、目录和 TCP 套接字句柄归打开它们的线程所有。工作线程可自行监听或连接，
结束时关闭仍由其持有的文件、目录和套接字，并释放它持有的互斥锁。终端输入和 GUI 由主线程处理。

`Mutex.lock()` 与 `Semaphore.acquire()` 成功时返回 1。对应的非阻塞方法在资源忙时
返回 0。所有无效操作返回 -1。用 `Mutex.lock_for(milliseconds)` 和 `Semaphore.acquire_for(milliseconds)` 限制等待时间，
超时返回 0。`AtomicInt.add(delta, result)` 以单次操作更新并返回新值。
一个进程可同时保留 32 个未合并任务及 128 个同步对象。

`IntChannel` 提供容量 1 到 256 的共享 FIFO 通道。发送在队列满时等待，
接收在队列空时等待。`try_send` 遇到满队列返回 0，`try_receive` 遇到空的
开启队列返回 -2。`send_for(value, milliseconds)` 和 `receive_for(result, milliseconds)`
可限时等待，超时分别返回 0 和 -2。接收超时保留结果。调用 `seal` 后仍可读完现有数据，读完返回 0。
等待者退出后可用 `close` 回收通道。
`IntChannel.send_batch(data, offset, count)` 等待队列可写，再发送当时容纳得下的项，
返回数量。依次传入后续偏移可发送整个缓冲区。`try_receive_batch(data, offset, capacity)`
读取当前可用的项，写入从偏移开始的连续单元；空队列返回 -2，封闭且读尽时返回 0。
无效参数返回 -1。批量与单项方法共享 FIFO，同次调用内的若干项连续入队。

`AtomicInt.compare_exchange(expected, desired, observed)` 在比较相等时替换，且始终在有效调用中报告原值。
`CountDownLatch` 减到零时释放全部等待者，适用于初始化和分批任务的完成通知。
`BytePipe` 发送 0 到 255 字节的完整记录，多个发送者的记录各自独立。
`try_receive` 在空间不足时返回 `BYTE_MESSAGE_SHORT` 并保留下一条记录，封闭后仍可读完已入队消息。

`Barrier.init(participants)` 创建可重复使用的阶段屏障。参与者调用 `wait()` 或
`wait_for(milliseconds)`，同一阶段中最后到达者收到 1，其余参与者收到 0。
某个参与者等待超时返回 -2，并中断该阶段。其它参与者收到 -3。
主线程也可以调用 `cancel()` 唤醒等待者。所有等待者离开后，`reset()` 允许再次使用。


```sh
yc examples/thread_sum.y --target native -o thread_sum
./thread_sum
```

## IR 与原生后端

流水线为预处理、语法分析、IR 生成、标签解析，再进入 Python VM 或 C11 原生后端。原生后端把 IR 指令展开为 C，已知目标的分支生成直接跳转，包括主程序计数器的常量加减，以及以 EIP 为偏移的跳转。其余动态跳转通过分派表定位目标。Zig、GCC 或 Clang 负责编译及链接平台二进制。默认采用 `-O2`，可用 `-O0` 缩短调试构建，或用 `-Os` 优先缩小可执行文件。

`#include` 的诊断会显示引用处的文件、行号和列号，嵌套引用也会定位到相应文件。找不到或无法打开的引用会发出警告。使用 `--strict-includes` 可将这些警告提升为编译错误。引用文件的编码须为 UTF-8，可带 BOM。
用 `-I DIR` 或 `--include-dir DIR` 增加项目头文件目录，可按搜索顺序重复使用。
尖括号引用先搜索这些目录。双引号引用先搜索当前源文件的目录及运行目录，再搜索自定义目录。
`yc program.y --check` 检查源码。`yc program.ir --from-ir --check` 检查手写 IR。
`yc program.y --check --diagnostic-format json` 把每条诊断作为一个 JSON 对象写到标准错误。
对象包含 `severity`、`path`、`line`、`column` 和 `message`。行列从 1 开始，未知位置为 `null`。
两种命令只进行静态检查，可在构建前运行。

源码注释在处理预处理指令前移除。注释中的指令不执行，字符串中的 `//` 和 `/* ... */` 保留为文本。删除注释也会保留行列位置。
活动条件分支里的 `#error 消息` 会停止编译，并指出所在文件、行与列。

语法错误会尽量显示原始文件的行号和列号，包括嵌套包含文件中可准确定位的代码行。
宏展开等转换改变列位置时，诊断仍保留源文件和行号。无法定位列时，JSON 中的列为 `null`，文本仍显示预处理后的语法上下文。

宏替换保留字符串和字符字面量。函数式宏支持嵌套调用，也会报告自递归展开错误。
条件编译只处理当前启用分支中的 `#include`。头文件中的宏定义从包含位置开始生效。
未闭合的块注释和不匹配的条件指令会显示所在的源文件、行号和列号。

通过 `--from-ir` 执行或编译 IR 时，语法错误会显示文件和出错位置。行号、列号从 1 开始，按输入文本计数。运行时错误中的 IR 指令编号从 0 开始。

保存 IR 或原生程序时，编译器先在输出目录内写入完整文件，再替换目标。写入或替换失败时，原有文件保留。使用 `--from-ir` 导出 IR 时，语法检查通过后才保存。

`IntVector.set()`、`insert()` 和 `remove_at()` 修改现有元素或索引位置。
成功返回 1，索引无效或插入时容量已满返回 0。删除时通过输出数组返回被移除的值。

编译器检查普通函数和方法的参数数量，并允许在定义之前调用。带参数初始化器的定义沿用既有行为。

`parse_int(text, count, result)` 解析完整的有符号十进制字段。成功返回 1 并写入结果，
空字段、非数字或超出 64 位范围时返回 0，保留结果原值。

在条件中，`&&` 的优先级高于 `||`，两者都从左至右短路求值。可加括号显式调整组合顺序。`!(条件)` 对条件结果取反，保持内部的短路顺序。
整数表达式也可以直接用作条件，零为假，非零为真。`while(1)` 可搭配 `break` 使用。

比较和逻辑条件可直接用于返回值、赋值、初始化和函数参数。作为值时，条件结果为整数 `0` 或 `1`，逻辑运算保持原有短路顺序。

IR 是逐行文本。空行和 `//` 注释不占指令位置。需要提供预先解析好标签的 IR，跳转偏移相对当前指令。Python VM 和原生后端共享 IR 解析规则，使用有符号 64 位整数和 100,000 个可寻址内存单元。两个运行时都检查整数溢出、除零、非法跳转、越界访问及 Unicode I/O 错误。运行时诊断中的指令位置从 0 开始。

当程序的跳转目标都能静态确定时，原生后端直接生成分支并省去动态分派表。连续的空操作共用后继代码，跳转目标和指令编号保持原值。IR 常量折叠会保留所有分支入口，并保留原有的溢出检查。
原生后端在可能发生运行时错误或观察到当前指令位置的路径上更新程序计数器。读取 EIP 时仍得到当前 IR 指令编号。编译期已确认在范围内的固定地址可以直接访问，动态地址仍在运行时检查。
如果所有指令都保持初始栈帧基址，后端会将确定的帧相对位置转换成固定地址，并按转换后的指令判断是否需要动态分派。

二元整数运算的优先级从高到低依次为乘除取余、加减、按位与、按位异或、按位或。同优先级从左到右计算，可用括号调整结合顺序。算术表达式中的一元 `!` 对整数执行按位取反。

对象方法可通过 `this.method()` 调用同一对象的其他方法，并可用 `this.field`
访问当前对象的字段。多层字段上的方法也可直接调用，如 `box.counter.get()`。
函数或方法定义可以位于调用者之后。
分支和循环的块内声明优先绑定到当前块。同名变量可分别用于相邻块。
早期程序在块外使用已声明的块内名称时，仍可读取同一函数或全局帧中保留的第一个同名声明。

`&variable` 取得内存单元地址，`*pointer` 读取对应单元。写入可用
`*pointer = value`。地址以 Y 的内存单元为单位。固定多维数组以行优先顺序存储，可用常量或变量下标读取、赋值和取地址。直接声明的数组会检查每一维的下标。数组形参接收调用者提供的基址和容量约定。未显式赋值的变量、字段和数组元素在每次声明时清零。对象字段的初始值表达式按声明顺序为每个实例执行，可读取之前声明的字段。

`defer file.close();` 将一次调用登记到当前代码块。运行到块末尾，或经 `return`、`break`、`continue` 离开块时，已登记的调用按逆序执行，参数和接收对象在执行时求值。顶层登记的调用在程序运行到文件末尾时执行。

`int adjust(ref Counter item, ref int value)` 声明两个引用形参。调用侧用 `adjust(&counter,&value)` 传入地址。函数内的方法调用、字段访问和对 `value` 的赋值直接作用在调用者的对象和变量上。

原生构建可给出 `--cache-dir output/runtime-cache` 或环境变量 `Y_CACHE_DIR`。
普通 Y 源码构建按展开后的文本和编译器实现缓存 IR，位置相关的调试构建生成当前输入的调试资料。
GCC 或 Clang 另缓存目标文件，按工具链、目标、优化参数、环境与预处理后的 C 代码区分。
同一缓存键的并发缺失由文件锁协调。缓存不可用或等待超时时可以继续独立构建。

`--cc-timeout SECONDS` 限制单次 C 工具链调用。超时会结束构建并保留已有输出。Linux 主机也会终止该次工具链调用所属的进程组。缓存目录适合由当前用户或可信构建进程管理，清空后可重新生成。Zig 使用自身的构建缓存。
`--windows-gui` 为 Windows 程序选择 GUI 子系统，启动时不打开控制台窗口。`--gui-backend win32` 为使用 `gui.y` 的 Windows 程序启用系统控件，`--gui-backend tk` 使用 Tcl/Tk。
`-Os` 优先减小程序体积，并精简链接后的符号表。与 `--native-debug` 一起使用时保留调试符号。

应用可在文件作用域用 `extern int scale(int value, int factor);` 声明原生函数。构建时用 `--native-source bridge.c` 链接 C 适配文件，用 `--native-lib NAME` 链接它需要的库。这里的 C 函数签名为 `int64_t y_ext_scale(const int64_t *args, int64_t count)`。编译器会检查 Y 调用的参数数量，参数与返回值使用有符号 64 位整数。VM 执行到原生调用时会给出诊断。手写 IR 可使用 `NCALL scale 2`。

| 类别 | 指令 |
| --- | --- |
| 内存与栈 | `ALLOC`、`MOV`、`LEA`、`SEA`、`ADDR`、`PUSH`、`POP`、`CLEAR`、`CHECKIDX`、`FRAME`、`CALL`、`RET` |
| 运算 | `ADD`、`SUB`、`MUL`、`DIV`、`MOD`、`AND`、`OR`、`XOR`、`NOT` |
| 比较和控制流 | `GREATER`、`LESS`、`EQUAL`、`LE`、`GE`、`RF`、`JMP`、`JPIF`、`JPNIF`、`NOP`、`EXIT` |
| 终端 I/O | `IN`、`OUT`、`OUTNUM`、`ERR`、`ERRNUM`、`FLUSH` |
| 系统服务 | `SYS`，服务编号为立即数，参数从 EBP 指向的位置读取，结果写入 EAX |
| 原生扩展 | `NCALL`，从 EBP 指向的位置向应用链接的 C 适配文件传入整数参数，结果写入 EAX |

系统服务编号和手写 IR 的调用约定见 [IR ABI](docs/IR_ABI.md)。

当前重点是整数、控制流、函数、结构体和数组。旧版 `src/Cyvm.cpp` 是独立的实验 VM。以上 CLI 和系统库以 Python VM 和原生后端为准。

`working_directory(buffer, capacity)` 把当前目录写为 Unicode 码点并以 NUL 结尾。
成功返回码点数，容量不足返回 -2，其他错误返回 -1。失败时保留缓冲内容。

标准库 `stdio.y` 提供 `is_terminal(STREAM_STDIN)`、`is_terminal(STREAM_STDOUT)`
和 `is_terminal(STREAM_STDERR)`。连接终端时返回 1，重定向时返回 0，无效参数返回 -1。

## 调试

`yc program.y --target ir --debug-symbols -o program.ir` 在 IR 注释中保存函数、方法、变量名、数组维度和可定位的源码行。
重新打开时可用 `yc program.ir --from-ir --breakpoint Class.method` 按名称暂停。
也可使用 `--breakpoint "program.y:12"` 或调试器内的 `break program.y:12`。
同一行有多个可定位的语句时，会在每个语句的入口设置断点。宏展开生成的语句沿用调用宏的源码行。类型别名、常量和枚举展开时保留关联代码的源码行。
`step-line` 执行到另一个可定位的源码行，允许进入调用的函数。
`next-line` 会跨过调用，随后在当前函数或调用方的另一行暂停。`next` 每次执行一条 IR 指令。
这些注释对 VM 普通执行和原生构建没有影响。
调试时用 `print NAME` 查看函数参数或标量变量。同名时优先显示当前函数的变量。
用 `print buffer[3]` 查看数组元素。多维数组可写作 `print matrix[1][2]`。
`watch` 也可接收同样的元素表达式。下标使用十进制，适用于已记录的全局数组、局部数组和数组形参。
`--debug-symbols` 将数组维度保存在 IR 注释中，可在重新载入 IR 后使用这些命令。
在分支和循环内部，调试器使用当前指令所在块的变量。执行到外层后，
同名变量按外层作用域解析。该范围随调试 IR 一同导出。
`locals` 列出当前可查看的标量值与数组维度。同名变量使用 `print` 的查找规则。
`watch NAME` 在值变化时暂停。局部变量的观察点随该次函数调用返回而结束。

`yc program.y --backtrace-on-error` 在 VM 运行出错时打印函数调用栈。源码和带符号的 IR 提供出错语句及调用位置。

原生程序可用 `yc program.y --target native --native-debug -o program` 构建。
这个选项生成调试行表并默认使用 `-O0`，便于在调试器中按 `program.y:行号` 设置断点。
用 Zig 构建 Windows x64 调试目标时，DWARF 行表保存在 PE 内，可随可执行文件一起交付给支持 DWARF 的调试器。
对于 `--from-ir`，行表优先使用导出的源码位置，否则使用 IR 文件的行号。

大型动态 IR 的原生编译把入口分派拆成多个 C 函数，跨段仍按原指令索引跳转。
普通的小型程序保持原有布局。大型程序可用 `--cache-dir` 复用已构建的对象。
`--target c --native-debug` 可导出含源码行指令的 C。
生成的原生符号对应 C 后端，Y 变量和函数调用帧可在 VM 调试器中检查。
VM 工作者故障也可用 `--backtrace-on-error` 定位调用位置。
程序可直接运行，这个选项无需进入交互式调试。

`yc program.y --max-steps 10000` 最多执行 10,000 条 VM 指令。如果程序仍在运行，
会报告下一条指令的索引并以失败状态退出。此选项可用于排查死循环，也可与调试命令文件一起使用。

使用 `yc program.y --debug` 在第一条 VM 指令暂停。可用 `--breakpoint INDEX`
设置一个或多个断点，编号从 0 开始，空行和注释不计入编号。
直接调试 Y 源码时也可按函数名设断点，例如 `--breakpoint main` 或
`--breakpoint File.open`。原始 IR 输入使用指令编号。
在断点暂停后输入 `ignore TARGET COUNT`，可跳过接下来的指定次数。
调试器支持 `next`、`continue`、`regs`、`mem`、`stack`、`perf`、
`break INDEX`、`delete INDEX` 和 `quit`。调试信息写入 stderr。
`finish` 执行完当前函数，在返回调用方时暂停。
`yc program.y --profile` 输出主 VM 的指令总数、各指令次数和峰值栈深。
统计以 JSON 写入标准错误，程序的标准输出和退出状态照常保留。
`break TARGET if score >= threshold[0]` 仅在条件成立时停下。条件可比较整数、寄存器、当前作用域变量和数组元素。
`ignore` 只计条件成立的次数。变量无法解析时会在该位置暂停并显示原因。
`until TARGET` 在到达指定指令、函数或源码行时只暂停一次。普通断点仍有效。
`watch ADDRESS_OR_REGISTER` 监视一个内存地址或寄存器。值改变后，调试器在下一条
指令前暂停。`unwatch` 取消监视，`watchpoints` 显示当前监视列表。
`list` 显示当前指令前后的 IR，`breakpoints` 列出断点。由 Y 源码生成的
普通函数栈帧可用 `backtrace` 查看调用链中的 IR 返回位置。直接调试 Y 源码时，
调用链还会显示可解析的函数名和方法名。
使用 `--debug-commands FILE` 时，调试器从文件读取命令，程序继续从 stdin 读取输入。

## 测试与发布

```sh
python -X utf8 tests/test_all.py
python -X utf8 tests/test_e2e.py
python -X utf8 -m unittest -v tests.test_cache tests.test_diagnostics tests.test_ir tests.test_native tests.test_remote_admin
python -m pip wheel --no-deps --wheel-dir dist .
```

GitHub Actions 在 Windows 和 Linux 上运行 VM 与原生用例，安装生成的 wheel 后再执行终端示例，并从同一 IR 交叉构建两种格式。源码发行前应确认项目的许可证和最低支持的目标系统版本，并在相应系统上运行测试。
