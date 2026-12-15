# y_compiler

[编译实验室](https://youshengithub.github.io/y_compiler/learn.html) · [项目网站与交互示例](https://youshengithub.github.io/y_compiler/) · [下载预览版](https://github.com/youshengithub/y_compiler/releases)

Y 是一门面向教学的 C 风格实验语言。打开[在线编辑器](https://youshengithub.github.io/y_compiler/learn.html?write=1)，输入 `outnum(6 * 7);`，按 Ctrl + Enter 就能看到 `42`。点行号设断点，点「调试」逐步观察变量、寄存器和栈内存。点代码还能追到语法规则、类型、IR 指令和生成的 C 代码。编译和运行都在浏览器本地完成，无需安装。

[课堂目录](docs/LEARN.md#课堂目录)收录 7 个主题、40 个实验。试试[短路求值](https://youshengithub.github.io/y_compiler/learn.html#short_circuit)、[递归与调用深度](https://youshengithub.github.io/y_compiler/learn.html#recursion)和[数组越界找错练习](https://youshengithub.github.io/y_compiler/learn.html#bounds/compare)。每课都可以预测输出、改一处代码，再比较执行过程。

[算法专题](https://youshengithub.github.io/y_compiler/learn.html#algorithms)有 12 课。打开[冒泡排序](https://youshengithub.github.io/y_compiler/learn.html#bubble)，点「播放关键步」看每次相邻比较，再切到单条指令观察交换。也可以跟踪[动态规划填表](https://youshengithub.github.io/y_compiler/learn.html#stairs)和[广度优先搜索的队列](https://youshengithub.github.io/y_compiler/learn.html#bfs)。

从仓库运行 `python main.py learn`，用浏览器打开 `output/learn.html`。也可以用 `python main.py learn 路径/程序.y --run` 给自己的程序录制回放。[课堂实验和命令说明](docs/LEARN.md)

点「语法树文件」可查看并下载交互树图、文本树、节点 JSON 和语法原文。点节点对照源码和中文解读，见[表达式树](https://youshengithub.github.io/y_compiler/learn.html#expression/tree)与[冒泡排序树](https://youshengithub.github.io/y_compiler/learn.html#bubble/tree)。

VM 回放支持按实际调用栈分块查看内存，点击递归中的不同调用查看各自变量，展开数组与对象字段。见[栈帧操作说明](docs/LEARN.md#按函数和栈帧查看内存)和[完整示例](examples/stack_frame_inspection.y)。

[易用性更新与可运行示例](docs/USABILITY.md)介绍 `let`、`guard`、可变参数、分块与滑窗、数值与系统库，以及 `yc doc`。

用 `yc parse-tree` 导出可缩放、可搜索的 HTML 节点图，点开每个节点即可查看匹配的语法分支和子节点。[解析树导出说明](docs/PARSE_TREE.md)

Y 也支持原生应用开发。可以接入已有的 C/C++ 库，用类型推导减少重复声明，在同一套工具里构建、测试并调试程序。

编译器接受 Y 源码或文本 IR，可生成 Windows x64、Linux x64 和 Linux ARM64 原生程序，也可用自带的 Python VM 执行 IR。

## 安装与快速开始

一个 Y 文件可以直接从这几行开始。

```y
for (auto i in range(3)) {
    println(i);
}
```

默认可直接调用 `println`、`range`、`list`、`dict`、`set`、`pair`、`triple`、`split` 和统计函数 `sum`、`min`、`max`、`any`、`all`。常用模块也能直接写短名，例如 `io::println(value)` 和 `math::checked_add(18, 24)`。默认模块名有 `args`、`bytes`、`collections`、`fs`、`io`、`iter`、`math`、`option`、`result`、`text`。编译器按需加载标准库模块及其依赖。项目自己的同名函数或类型、命名空间和显式模块别名按各自的作用域解析。项目模块与第三方库通过 `import` 引入。

需要 Python 3.11 或更新版本。在仓库目录中安装 CLI：

```sh
python -m pip install .
yc --version
yc examples/terminal.y
```

Windows 如果提示找不到 `yc`，可以用同一个 Python 直接运行 `python -m ycompiler --version`。在其他命令中也可以把 `yc` 换成 `python -m ycompiler`，后面的参数照常写。

也可在源码目录用 `python main.py` 替代 `yc`。仅运行 VM 或导出 IR 时只需要 Python。生成原生程序还需要 Zig，或适用于目标平台的 GCC/Clang 工具链。Windows x64 已安装 Visual Studio 或 Build Tools 的 C++ x64 工具时，可以用 `--cc cl` 链接采用 MSVC ABI 的库。编译器在普通终端也会查找已安装的 MSVC 工具和 Windows SDK。构建后，目标程序运行时无需 Python 或 Zig。

直接运行 Y 源码时，VM 会尝试保存默认的 `IR.txt`。默认文件无法保存时，程序仍可运行。需要保存 IR 产物时，可显式指定 `-o`。

```sh
# 从 Y 源码导出 IR
yc examples/terminal.y --target ir -o output/terminal.ir

# 从同一个 IR 生成两种可执行文件
yc --from-ir output/terminal.ir --target x86_64-windows --cc zig -o output/terminal.exe
yc --from-ir output/terminal.ir --target x86_64-linux --cc zig -o output/terminal

# 检查原生后端生成的 C 代码
yc --from-ir output/terminal.ir --target c -o output/terminal.c

# 可选压缩可证明安全的 Y 源码 IR，供 VM 运行或导出
yc examples/number.y --compact-ir --target vm
yc examples/number.y --compact-ir --target ir -o output/number.compact.ir

# 在当前平台构建，可直接输入 Y 源码
yc examples/number.y --target native --cc zig
```

`--compact-ir` 会删去静态控制流无法到达的指令，并重映射跳转、调用和调试位置。包含间接跳转、程序计数器读写或 `yc-unsafe` 标记的程序会保留原有指令布局。该选项只用于 Y 源码的 VM 和 IR 目标。

用 `--target cpp-adapter` 可以检查 C++ 绑定产生的包装函数。它从 Y 源码或 `--from-ir` 导出一个 `.cpp`，保留头文件和可用的 Y 源码位置，导出时无需 C++ 工具链。生成的文件包含用于原生构建的绑定代码。构建完整程序仍使用 `--target native`。

```sh
yc examples/native_cpp_string.y --target cpp-adapter --native-cpp-header string -o output/cpp-string.cpp
```

在 x86-64 Linux 的源码目录可以用 GCC 构建并运行终端示例。项目包含 C++ 绑定时，同一套工具链还需要 `g++`。

```sh
python3 main.py examples/terminal.y --target x86_64-linux --cc gcc -o output/terminal-gcc
printf 'Y\n' | ./output/terminal-gcc
```

Linux ARM64 使用 `--target aarch64-linux`。可在 ARM64 Linux 上直接使用 GCC，也可从其他主机用 Zig 或 `aarch64-linux-gnu-gcc` 构建。

Windows PowerShell 中运行 `.\output\terminal.exe`，Linux 中运行 `./output/terminal`。两个程序都可接受终端输入和重定向的 UTF-8 输入。可以用 `Y_CC` 环境变量固定工具链，或传入 `--cc /path/to/zig`。用 Zig 构建 Linux 程序时，使用 GUI、C++、原生链接库或运行时库搜索路径的项目默认选择动态 glibc，其余使用静态 musl。也可以在命令行写 `--linux-libc glibc` 或 `--linux-libc musl`，或在 `[native]` 中设置 `linux_libc`。静态构建所链接的库须适用于目标 musl。

从 Windows 复制 Linux 产物后，若执行权限未保留，可在 Linux 上运行 `chmod +x output/terminal`。

## 编译器与运行时

| 环节 | 入口与职责 |
| --- | --- |
| CLI | `main.py` 调用 `src/cli.py`，负责选择输入、目标格式、构建缓存和调试模式。 |
| 源码前端 | `src/frontend/`。预处理、语法解析、指令生成和后处理分别在 `preprocessor.py`、`parser.py`、`codegen.py` 和 `postprocessor.py`，语法规则在 `grammar.txt`。 |
| IR | `src/ir.py` 统一校验指令、寻址和调试注释，供前端、VM 和原生后端使用。 |
| 参考 VM | `src/vm/`。`runner.py` 执行 IR 并处理调试命令，`system.py`、`concurrency.py` 和 `gui.py` 提供 VM 运行时服务。 |
| 原生后端 | `src/native.py` 将 IR 降级为 C 并调用目标工具链。`src/runtime/` 包含按需链接的 C 运行时、头文件及 VM 和原生后端共用的 Tk 控件脚本。 |
| 历史实验 | `src/legacy/` 保留独立的 C++ 实验 VM。 |
| 标准库 | `lib/` 提供面向对象接口。Python VM 和原生后端共同使用 [IR ABI](docs/IR_ABI.md) 所定义的具名 `HOST` 服务。 |

### Y 程序如何变成可运行程序

```mermaid
flowchart TB
  subgraph inputs["项目输入"]
    SOURCE["Y 源码<br/>.y"]
    PROJECT["yproject.toml<br/>入口、目标、依赖约束"]
    LOCK["y.lock<br/>锁定的依赖版本与摘要"]
    FOREIGN["C/C++ 头文件与库"]
  end

  subgraph compiler["Y 编译器与运行时"]
    CLI["yc 命令行<br/>或 python main.py<br/>Python 3.11+"]
    FRONT["源码前端<br/>预处理、语法与语义分析、类型推导、泛型与重载"]
    IR["统一 IR<br/>VM 与原生后端共用"]
    VM["Python VM<br/>解释执行 IR"]
    NATIVE["原生后端<br/>IR → C，并生成 C++ 绑定入口"]
    BIND["yc bind-header<br/>可选：用 libclang 解析头文件"]
    DECL["Y 外部函数与类型声明"]
  end

  subgraph target["目标平台"]
    TOOLCHAIN["C/C++ 编译与链接<br/>Zig、GCC、Clang、MSVC<br/>需要 C++ 时使用 g++、clang++ 或 cl"]
    APP["Windows / Linux 原生程序"]
  end

  subgraph tools["开发与交付工具"]
    LIB["yc lib<br/>依赖求解、版本锁定、恢复"]
    ENV["yc env / yc doctor<br/>管理环境并检查工具链"]
    TEST["yc test / yc doctest / yc fmt"]
    EDITOR["VS Code 扩展<br/>LSP 补全与诊断；DAP 调试"]
    VMDEBUG["VM 调试器<br/>断点、单步、局部变量"]
    NATIVEDEBUG["GDB / LLDB / CDB<br/>原生程序调试"]
  end

  SOURCE --> CLI
  PROJECT --> CLI
  LOCK --> CLI
  PROJECT --> LIB --> LOCK
  FOREIGN --> BIND --> DECL --> CLI
  CLI --> FRONT --> IR
  IR --> VM
  IR --> NATIVE --> TOOLCHAIN --> APP
  FOREIGN --> TOOLCHAIN
  ENV -.-> CLI
  ENV -.-> TOOLCHAIN
  TEST -.-> CLI
  EDITOR -. LSP .-> FRONT
  EDITOR -. DAP .-> VMDEBUG
  VMDEBUG -.-> VM
  NATIVEDEBUG -.-> APP

  classDef input fill:#EFF6FF,stroke:#2563EB,color:#172554
  classDef compile fill:#ECFDF5,stroke:#059669,color:#052E16
  classDef target fill:#FFF7ED,stroke:#EA580C,color:#7C2D12
  classDef devtools fill:#F5F3FF,stroke:#7C3AED,color:#2E1065
  class SOURCE,PROJECT,LOCK,FOREIGN input
  class CLI,FRONT,IR,VM,NATIVE,BIND,DECL compile
  class TOOLCHAIN,APP target
  class LIB,ENV,TEST,EDITOR,VMDEBUG,NATIVEDEBUG devtools
```

VM 直接执行统一 IR，便于快速运行和调试。生成原生程序时，后端把 IR 转成 C，并按需加入 C++ 绑定代码，再交给目标平台的编译器和链接器；生成的程序运行时不需要 Python 或 Zig。`yc lib`、`yc env`、测试命令和编辑器扩展围绕同一项目清单工作。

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
| `std.time` | UTC 与固定偏移时间文本互转，取得当前 Unix 毫秒 |
| `std.json` | 解析和校验 JSON，按键或下标取值，原子写入 JSON 字符串文件 |
| `std.csv` | 逐行读取 CSV，按列取文本，原子写入整张表 |
| `std.unicode` | Unicode 大小写转换、忽略大小写匹配和 NFC、NFD、NFKC、NFKD 正规化 |
| `std.encoding` | 字节与 Base64、十六进制文本互转，URL 组件转义 |
| `std.hash` | SHA-256 文本与字节摘要、分块更新及独立状态副本 |
| `std.sets` | 整数与文本集合、去重及成员查询 |
| `std.random` | 可复现的随机数、区间采样和数组打乱 |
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
| `number_buffer.y` | `IntBuffer` 和 `RealBuffer` 可动态增长，支持数组和切片批量读写 |
| `utf8_file.y` | `Utf8FileReader` 缓冲式 UTF-8 字符、文本行读取和按字节定位 |
| `utf8.y` | 严格的 UTF-8 与 Unicode 码点转换 |
| `text_builder.y` | `StringBuilder` 文本拼接与整数格式化 |
| `json.y` | `JsonReader` 逐事件解析，支持读取整数、实数和布尔值 |
| `json_writer.y` | `JsonWriter` 构建有界 JSON 文本，支持写入有限实数 |
| `checksum.y` | `Crc32` 流式文件校验 |
| `file_checksum.y` | `crc32_file(path, length, limit)` 读取文件并返回 CRC32，`-1` 表示失败，传入 `limit=-1` 表示读到 EOF |
| `net.y` | `TcpStream`、`TcpListener`、`tcp_*` 句柄函数和多套接字等待 `net_wait` |
| `endpoint.y` | `SocketEndpoint` 拆分和格式化主机与端口，支持方括号 IPv6 格式，参见 [TCP 端点示例](examples/tcp_endpoint.y)，用 `--arg=6` 运行 IPv6 回环 |
| `framed_tcp.y` | `FramedTcpStream` 有界 TCP 消息及超时恢复 |
| `udp.y` | `UdpSocket` 绑定、单报文收发与来源端点 |
| `string.y`、`array.y`、`math.y` | 字符数组、整数数组和整数运算的常用函数，`array_move` 支持重叠区间 |
| `decimal.y` | 有符号 64 位定点小数的精确解析和格式化 |
| `real.y` | 64 位浮点数的十进制解析和格式化 |
| `terminal.y` | 面向对象的终端输入和输出 |
| `gui.y` | `Window`、`Label`、`Button`、`TextField`、`CheckBox` |
| `latch.y` | `CountDownLatch` 一次性阶段完成通知 |
| `byte_pipe.y` | `BytePipe` 多线程之间传输可变长字节消息 |
| `thread.y` | `Thread`、`Mutex`、`Semaphore`、`AtomicInt`、`IntChannel` |
| `thread_group.y` | `ThreadGroup` 批量提交线程，按提交顺序查询结果，支持共享等待时限，参见 [线程批量求和示例](examples/thread_group_sum.y) |
| `stdlib.y` | 引入 `stdio.y`、`math.y`、`string.y`、`array.y`、`process.y` |

`encoding::to_base64(span)?` 和 `encoding::to_hex(span)?` 返回拥有的文本。用 `from_base64(text)?` 或 `from_hex(text)?` 可取回拥有的字节缓冲区。`url_quote` 和 `url_unquote` 适用于单个 URL 组件。解码时 `+` 保持原义。示例展示带零字节的数据以及中文 URL 组件。[编解码示例](examples/encoding.y)

`unicode::normalize(source)?` 默认按 NFC 处理 Unicode 15.0 文本，也可指定 `"NFD"`、`"NFKC"` 或 `"NFKD"`。结果是独立的拥有文本，可用 `using auto` 保留，然后通过 `view()` 读取。NFC 与 NFD 用于规范等价的拼写，NFKC 与 NFKD 也会统一全角字母等兼容字形。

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

函数调用可直接使用字符串字面量，例如 `print_str("你好", len("你好"));`。字面量在调用方的栈帧中按 Unicode 码点暂存。
双引号和反斜杠可写为 `\"` 和 `\\`。例如 `"{\"count\":1}"` 可作为 JSON 文本传入解析器。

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

模块方式用 `import std.args as args;`。`args::count()` 返回应用参数数量，`using auto path = args::get(0)?;` 读取第一个参数，`path.view()` 得到文本。用 `yc run -- "我的文件.txt"` 从命令行传入参数。

```y
using auto arguments = args::Reader();
while (arguments.next()?) {
    auto name = arguments.name()?;
    if (!arguments.is_option()) {
        out(name);
    }
}
```

`Reader` 识别 `-n`、`--name`、`--name=value` 和选项终止符 `--`。需要选项值时调用 `arguments.take_value()?`，它会取到附带的值或下一项。附带的空值也可读取，缺失值会返回错误。`name()` 的文本视图在读取器继续前进、取值或关闭前有效。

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
可用 `append(text)` 直接添加文本，或用 `append(points, count)`、`append_char` 和 `append_int` 添加码点切片、单个码点或有符号整数。
`truncate` 缩短内容，`copy_to` 复制内容并在末尾补零，容量包含末尾零。两种切片接口都会检查实际长度，缓冲区不足时保留原有数据。`TextColumns.append("梨", 4, true)` 将文本按码点数右对齐到四列。

`Crc32` 调用 `init()` 初始化，`update(data, count)` 顺序加入最多 2048 个字节的分块。
`digest()` 返回当前 CRC-32 值，`reset()` 可开始下一次计算。
`yc examples/file_crc32.y --arg=PATH` 可校验一个文件。

`hash::sha256(data)?` 接受 UTF-8 文本或字节区间，返回小写十六进制摘要。分块读取时用 `auto digest=hash::Sha256();`，逐次调用 `digest.update(chunk)?`。`hexdigest()?` 返回文本，`digest()?` 返回 32 字节缓冲区。查询结果后可以继续追加数据。普通赋值复制当前状态，后续追加彼此独立。[SHA-256 算法规范](https://csrc.nist.gov/pubs/fips/180-4/upd1/final)

`JsonReader.init(text, count)` 接收至多 4096 个 Unicode 码点。`next()` 逐个返回
`JSON_OBJECT`、`JSON_KEY`、`JSON_STRING`、`JSON_NUMBER` 等事件，嵌套深度上限为 64。
将迭代读到 `JSON_END` 才完成整个文档的验证。语法错误时返回 `JSON_ERROR`，
用 `error_index()` 读取从零开始的码点下标。`copy_text` 返回解码后的键或字符串，
也可返回数值的原始文本。`read_i64` 对整数返回 1，对小数、指数和超出 64 位的整数返回 0。

读取 UTF-8 文件时用 `JsonReader.open_file(path, length)`，并用 `defer reader.close();` 关闭。文件按块读取，整个文档可以超过 4096 个码点，每个键、字符串和数字仍最多包含 4096 个解码后的码点。遇到损坏的 UTF-8 或读取失败时，`input_error()` 分别返回 `UTF8_FILE_INVALID` 或 `UTF8_FILE_IO`。

处理对象时，可以用 `text_equals("name", 4)` 匹配当前键，用 `skip_value()` 跳过未知字段的值。跳过对象或数组时仍会校验其内部语法。

`JsonWriter` 用 `begin_object`、`key`、`write_string`、`write_i64`、`write_boolean`、
`write_null` 和对应的结束方法构建文档。数组可用 `begin_array` 与 `end_array`。
构建操作成功返回 0，调用顺序或数据无效返回 -1，超出容量或深度返回 -2。
内存模式最多存储 1023 个码点，并为结束各层容器预留空间。完成根值后，调用 `copy_to` 取出完整文档。

`JsonWriter.open_file(path, length)` 可以把更大的文档分批写入 UTF-8 文件。根值完成后调用 `commit()` 发布文件。用 `defer writer.abort();` 清理未提交的临时文件，原有目标只在提交成功时替换。
`JsonReader.read_fixed(scale, result)` 精确读取带小数或指数的数值。
使用 `JsonWriter.write_fixed(value, scale)` 写出相同定点格式，位数从 0 到 18。

`JsonReader.read_real(&value)` 把当前数字读成 `real`，`read_boolean(&flag)` 把当前布尔值读成 `bool`。读成功返回 `1`，读失败保留原值。`JsonWriter.write_real(value)` 默认写出 17 位有效数字，并拒绝 NaN 和无穷大。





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

## 命名空间

`namespace` 可以给相关的 Y 全局变量、函数、类和结构体加上限定名。两个命名空间可以各自定义同名声明。

```y
namespace geometry {
    class Point {
        real x;
        real y;
    };

    real distance(Point p) {
        return sqrt_real(p.x*p.x + p.y*p.y);
    }
}

geometry::Point p;
p.x = 3;
p.y = 4;
outnum(geometry::distance(p));
```

上例需要在文件开头加 `#include <real.y>`。在 `geometry` 内部可以直接使用 `Point`，外部用 `geometry::Point`。命名空间可以嵌套，也可以在同一文件或多个包含文件里继续添加声明。VM 调试器可以在 `geometry::distance` 这样的限定名上设置断点。

在命名空间中定义的全局变量也可以在内部直接读写。外部用限定名访问。例如，`settings::values[2]` 读取数组元素，`settings::counter.tick()` 调用对象方法。函数内的局部变量优先于命名空间中的同名变量。

## 泛型

类或结构体可以声明类型参数。编译器根据实际使用的类型生成字段布局和方法。

```y
class Pair<T, U> {
    T first;
    U second;
    T left() { return first; }
};

Pair<int, real> point;
point.first = 3;
point.second = 4.5;
outnum(point.left());
```

类型参数可以出现在字段、局部变量、方法参数和返回类型中。类型实参也可以是对象或另一个泛型类型，例如 `Pair<Pair<int, real>, int>`。对象类型应先声明，再用于创建泛型实例。用 `T: numeric` 可以将实参限制为 `int`、`double` 或 `real`。

泛型还可以接收整数实参。例如 `class Block<T, N:int> { T cells[N]; };` 可以实例化为 `Block<real, 32>`，方法里也可以直接读取 `N`。`int width<N:int>(const ref int cells[N]) { return N; }` 会从实参的定长数组推导 `N`。同一整数参数如果对应多个数组维度，各处大小必须一致。

用括号可把算式作为整数实参，例如 `Block<real, (2 * 16)>`。算式在编译期求值，也可以引用外层泛型中已确定的整数参数。

函数也可以声明类型参数，例如 `T twice<T: numeric>(T x) { return x * 2; }`，然后调用 `twice<int>(4)` 或 `twice<real>(1.25)`。泛型函数支持递归、默认参数、切片参数和按值返回数组。可以用 `&twice<real>` 取得这一版本的函数地址。

文本参数可直接声明默认字符串，例如 `void greet(text name="朋友") { println("你好，" + name); }`。调用 `greet()` 时使用默认值，调用 `greet("")` 时传入空文本。用命名实参可以只指定需要改变的参数。默认文本也可从前面的参数计算，例如 `text title=prefix+"报告"`。临时文本在本次调用结束后释放，要跨函数保存时可返回一份拥有的文本。

类型参数能从实参确定时，可以直接写 `twice(4)`。编译器也会从切片推导元素类型，从 `Box<int>` 这样的对象推导内层类型，并从 `&value` 推导引用的类型。同一个类型参数在多个实参中出现时，它们应推导出同一种类型。需要指定转换或只在返回值里使用的类型时，可以写明类型实参。

文件或命名空间中的函数可以直接写 `auto` 参数。例如 `auto add(auto left, auto right) { return left + right; }` 可用于 `add(2, 4.5)`，结果为 `real`。每个 `auto` 参数独立推导，也可以写 `auto values[]` 或 `ref auto value`。

类方法和 `init` 也能使用 `auto` 参数。例如 `auto adjust(auto value) const { return value + offset; }` 会按调用实参生成对应版本。方法仍遵循所属类的访问权限和 `const` 规则。对象类型可以在类之后、调用方法之前声明。

方法也可以声明具名泛型参数。`T identity<T>(T value) const { return value; }` 支持 `item.identity(3)` 和 `item.identity<real>(3)`。泛型类的方法可以同时使用类和方法各自的参数。数组长度也能作为方法参数，例如 `int size<T,N:int>(const ref T values[N]) const { return N; }`。

函数、方法和构造调用可以只写前几项泛型实参。对于 `T combine<T,U>(T first,U second)`，`combine<real>(1, 2)` 指定 `T` 为 `real`，并根据第二个值推导 `U` 为 `int`。

末尾的泛型参数可以带默认类型或整数。例如 `class Block<T, N:int=4> { T cells[N]; };` 允许写 `Block<real>`。默认值可以引用前面的泛型参数，例如 `N:int=4, M:int=(N+2)`。函数、方法和构造调用先使用显式实参及推导结果，再用泛型默认值补足剩余参数。类型声明、泛型别名和取函数地址也可省略有默认值的尾部实参。

具名泛型形参可以和 `auto` 形参一起使用，例如 `auto combine<T:numeric>(T first, auto second) { return first + second; }`。`combine<real>(1, 2)` 可以写出具名类型并推导 `auto` 对应的类型。

目标类型也可以补足泛型实参。例如对 `T initial<T>()`，`real value = initial();` 会从 `real` 推导 `T`。接收结果的定长数组还能提供长度，显式返回类型和普通函数的形参类型也可用于直接调用。已从实参或默认值推导出的类型保持不变。

`?` 也可以利用目标类型。例如对 `Result<T> read<T>()`，`int port = read()?;` 会推导调用返回 `Result<int>`。同一规则适用于方法和使用泛型别名的返回类型。没有目标类型和其他推导依据时，可以写 `auto port = read<int>()?;`。

嵌套调用也可传递目标类型。例如 `real value = echo(initial());`，或者 `add(initial(), 1.5)`，其中 `T add<T>(T a, T b)` 从第二个实参推导 `T`。有显式类型的条件分支和定长数组元素同样能提供目标类型。

省略带默认值的泛型参数时，编译器可根据默认表达式推导类型。例如 `auto add(auto a = 3, auto b = a + 0.5) { return a + b; }` 的 `add()` 推导出 `real` 结果。默认表达式可以访问前面参数的字段或元素，读取已确定的整数泛型参数，也可以引用声明所在命名空间的变量、已知接收者的字段或返回类型可推导的普通函数。默认值只补充尚未确定的类型，运行时只对省略的参数求值。

默认表达式的类型检查按调用需要进行。例如 `auto pick(auto value = 1.5) { return value; }` 的 `pick(4)` 推导出 `int`，`pick()` 推导出 `real`。

## 函数和方法重载

可以声明同名函数或方法，由参数类型区分。例如下面两个 `scale` 接受不同类型的参数，分别调用 `scale(3)` 和 `scale(3.0)` 即可选中对应签名。

```y
int scale(int value) { return value * 2; }
real scale(real value) { return value / 2; }
```

参数匹配同样适用于命名参数。参数类型与匹配程度相同时，编译器优先选择需要补的默认实参更少的签名。仅改变返回类型无法构成重载，两个候选同样合适时会报告歧义。

如果某个实参调用了尚缺类型的泛型函数，其他实参可以先缩小重载范围。对 `int read(int value, int offset)` 和 `real read(real value, text unit)`，`read(seed(), "ms")` 会根据文本实参选出能提供 `real` 目标类型的签名。要是候选需要为 `seed()` 推导不同的类型，调用者可用 `seed<real>()` 明确指定。

固定参数方法可以同时声明普通版本和同名泛型版本。优先选择满足条件的普通方法，普通候选都不适用时再推导泛型。签名提示、悬停和跳转会跟随编译器选择的声明。[方法调用示例](manual%20book/examples/workbook/method_fallback.y)

## 列表、字典和元组

用 `list`、`dict`、`pair` 或 `triple` 直接创建集合。列表和字典在写入时按需扩容，用 `using auto` 管理它们的存储。列表元素和字典值可以是同一种数值类型或 `text`，字典的键为 `text`。元组的字段可以是不同的 Y 值类型。

```y
result::Status main() {
    using auto scores = list([8, 9])?;
    scores.append(10)?;

    using auto counts = dict([pair(u8"苹果", 2), pair(u8"梨", 1)])?;
    counts.set("苹果", 3)?;

    auto [name, count] = pair(u8"苹果", counts.get("苹果").value_or(0));
    println(name);
    println(count);
    println(scores.get(-1)?);
    println(len(scores));
    println(scores.sum());
    return result::success();
}
```

这段程序依次输出 `苹果`、`3`、`10`、`3` 和 `27`。

- 用 `collections::List<int>()` 或 `collections::Dict<int>()` 建立空集合。列表支持 `append`、`extend`、`get`、`set`、`pop`、`size` 和 `clear`。负数下标从末尾算起，`-1` 访问最后一个元素。越界或从空列表弹出时会得到错误。
- 字典用 `set` 插入或替换，`contains` 检查键是否存在，`remove` 删除并返回是否找到。数值字典的 `get` 返回 `Option<T>`，可用 `is_some()` 判断有无结果，也可像示例那样给出缺省值。字典保存键的副本，因此调用方的文本释放后仍可查找。
- `pair(a, b)` 和 `triple(a, b, c)` 从传入的值推导字段类型。可以用 `auto [a, b] = pair;` 按位置解构，也可以用 `pair.first` 和 `pair.second` 取值。三元组的第三项为 `third`。文本字段可以直接写成 `pair("苹果", 2)`。
- `len(scores)` 和 `len(counts)` 查询集合变量当前的元素数，结果和 `size()` 一致。用 `for (auto score in scores)` 逐项读取数值列表，或用 `for (auto index, auto score in scores)` 同时取得下标。循环变量保存元素的值。每次检查是否继续时会读取列表当前的长度，清空列表会结束遍历，追加的元素可能在本轮循环内读到。

见 [手册中的集合实验](manual%20book/chapters/61-collections.tex) 和 [可运行源码](manual%20book/examples/workbook/collection_loops.y)。

### 文本列表和字典

```y
result::Status main() {
    using auto fruit = list(["苹果", "梨"])?;
    using auto cities = dict([pair("四川", "成都")])?;

    using auto last = fruit.get(-1)?;
    using auto city = cities.get("四川")?;
    println(last.view());               // 梨
    println(city.value_or("未知"));       // 成都
    return result::success();
}
```

文本列表和字典会复制写入的文本。用 `collections::TextList()` 或 `collections::TextDict()` 创建空集合。文本列表的 `get` 返回独立的 `OwnedText`，`pop` 取走并交出最后一项。字典的 `get` 返回 `Result<OptionalText>`，用 `?` 处理复制失败，再用 `is_some()` 区分缺键和空字符串。这些结果由其自己的 `using` 管理，在集合更新或清空后依旧有效。

用 `for (auto fruit_name in fruit)` 逐项读取文本，也可用 `for (auto index, auto fruit_name in fruit)` 同时取得下标。循环变量是 `text`，可以直接传给 `println` 或文本函数。循环持有当前项的副本，修改或清空原列表后，本轮仍可读取它。离开当前轮次后，如果还需要这段文本，可以先用 `append` 保存到另一个列表，或在循环外从原列表用 `get` 取得独立的文本。

### 下标、成员判断和切片

```y
using auto scores = list([4, 5, 6])?;
scores[-1] = 9;
auto last_two = scores[-2:];
auto counts = {"梨": 2, "苹果": 4};
counts["桃"] = 7;
if ("梨" in counts) {
    println(counts["梨"]);  // 2
}
```

列表支持负下标，`start:stop` 排除右端，可省略任一端。切片复制出一个新列表，`auto` 会释放它。列表越界和字典缺键会走当前的 `Result` 或 `try/catch` 错误路径。`in` 查询数值或文本是否在列表里，或文本键是否在字典里。

数值列表和文本列表均可用 `values.insert(index, item)?` 在指定位置前插入，超出两端的下标会裁剪到开头或末尾。`values.pop(index)?` 取出并删除指定项，省略下标时取最后一项。文本列表弹出的是自有文本，可用 `using auto` 管理。

`values.count(item)` 统计出现次数，`values.index(item, start=1)` 的下标查询可用 `value_or(-1)` 处理缺少项。`start` 和 `stop` 的负值从尾部定位，`stop` 对应的位置不参与搜索。`values.remove(item)?` 删除第一条匹配并返回是否删除。`values.reverse()?` 反转原列表，`values.reversed()?` 返回独立副本。

字典字面量用文本键。同一个键重复出现时，保留最后一个值。嵌套数值列表可写成 `auto scores_by_team = {"甲": [8, 9], "乙": [7]};`。各列表可有不同长度，元素类型须相同。取出的列表有独立存储。

用 `auto counts = dict();` 创建空字典。键是文本，值默认为整数。可以写 `dict<real>()` 或 `dict<text>()` 来指定值的类型。

用 `for (auto key in counts)` 遍历键，或用 `for (auto key, count in counts)` 同时读取键和值。列表推导式也可以直接遍历字典的键，例如 `[key for key in counts if len(key) > 1]`。单独取得列表时，可以写 `using auto keys = counts.keys()?;`、`using auto values = counts.values()?;` 或 `using auto entries = counts.items()?;`。每个键值对用 `first` 和 `second` 读取。数字值和文本值字典支持这三种列表，分组字典支持 `keys()` 和遍历键。

字典遍历读取进入循环时复制的内容，顺序由内部布局决定。修改或清空原字典后，本次循环仍能读完整份副本。文本键和文本值在本轮有效，可追加到另一个集合以保留它们。复制可能失败，因此字典遍历可用于 `try` 块或显式返回 `Result` 的函数。见 [从一行输入统计词频的示例](manual%20book/examples/workbook/dictionary_iteration.y)。

### 对象列表、并排遍历和排序

用 `auto people = list<User>();` 声明空列表，再用 `people.append(user)?;` 追加记录。`list()` 默认保存整数，`list<text>()` 保存文本。用 `auto` 或 `using auto` 接收这些空列表，都会在作用域结束时自动清理。

`list([first, second])?` 也接受对象，支持数值、布尔值、文本，以及由这些字段构成的子记录和定长数组。列表会复制记录里的文本。用 `auto user = people[0];` 取出一项后，即使覆盖原项或清空列表，也可以在 `user` 的作用域内继续读取它。`for (auto index, user in people)` 同时取得下标和本轮记录。含文本的循环记录是只读副本，可以用 `append` 把它保存到另一个列表。

见 [含文本的数据类列表示例](manual%20book/examples/workbook/text_record_list.y)。带 `close()` 的资源对象及含引用字段的类型需要单独管理。

`zip(left, right)?` 逐项生成带 `first` 和 `second` 的配对，长度以较短的一边为准。它接受两组数值列表，也接受含数值、文本或可复制记录的数组和切片。`sorted(scores)?` 返回有序副本，接受数值或文本数组及切片。列表可以用 `items.sort()?` 就地排序，或用 `items.sorted()?` 取得独立副本。三种写法都支持 `reverse=true` 降序排列，文本按 Unicode 码点顺序比较。[文本和数字示例](examples/text_and_numbers.y)

数值列表可用 `items.sort_by(&precedes, reverse=true)?` 传入自己的比较函数。该函数接收左值、右值和传入的 `reverse`，返回左值应排在右值之前的布尔值。

数值和文本列表的排序保持等价元素的原始顺序，逆序时也一样。`sorted_by` 使用相同的比较函数返回独立列表。排序遇到分配或读写失败时，当前列表可继续使用。

### 字符串插值

`println(f"共 {len(scores)} 项")` 会在原位求值并格式化表达式。用 `{{` 和 `}}` 输出花括号本身。需要保留文本时，可写 `auto label = f"共 {len(scores)} 项";`，再通过 `label.view()` 使用它。字符串字段支持现有的数值、布尔值和文本格式。

见 [集合和插值的可运行示例](manual%20book/examples/workbook/collection_conveniences.y)。

### 数据类、词频和分组

```y
data class User {
    text name;
    int score;
};

result::Status main() {
    auto user = User("小林", 8);
    println(user);  // User(name=小林, score=8)
    using auto counts = counter(["梨", "桃", "梨"])?;
    println(counts["梨"]);  // 2
    using auto groups = text_groups();
    groups.append("水果", "梨")?;
    auto fruit = groups["水果"];
    println(len(fruit));  // 1
    return result::success();
}
```

数据类按字段声明顺序生成构造方法，支持命名实参、`==`、`!=`、`equals` 和 `println`。字段可以是数值、布尔值或文本。文本字段使用 Y 的借用规则。

`counter` 接受文本数组、切片或文本列表。`defaultdict()` 供整数分组使用，`defaultdict<real>()` 供实数分组使用。`text_groups()` 保存文本组。调用 `append(key, value)?` 时按需创建组，单次下标读取取得独立的列表。

### 路径对象与逐项生成

`using auto root = path("examples")?;` 建立拥有型路径对象。用 `auto file = root / "config.json";` 拼接一个文件名，也可调用 `file.parent()?`、`file.suffix()?`、`fs::read_text(file)?`。用 `root.glob("*.json")?` 枚举当前目录，`*` 匹配任意长度的字符，`?` 匹配一个 Unicode 码点。

`root.rglob("*.json")?` 把相同的文件名模式应用到各级子目录。`max_depth=0` 只查看当前目录，`max_depth=1` 也查看下一层。搜索区分大小写，包含以点开头的名字，遇到目录链接时可将链接名加入结果。只会深入识别为普通目录的子项。结果按系统枚举顺序返回，可调用 `matches.sort()?` 获得稳定顺序。

用 `path("output/daily")?` 创建路径对象后，可调用 `daily.mkdir(parents=true, exist_ok=true)?` 建立所需目录。文本路径也可直接传给 `fs::mkdir`。`parents` 允许顺序建立缺失的父目录，`exist_ok` 允许目标已是普通目录。目标路径已被文件或链接占用时返回错误。

用 `file.name()?`、`file.stem()?` 取得文件名和去掉末段扩展名的名称。`file.with_name("备份.json")?` 与 `file.with_suffix(".txt")?` 返回同一目录下的新路径对象，传入空扩展名可去掉当前扩展名。`file.exists()?`、`file.is_file()?`、`file.is_dir()?` 和 `file.stat()?` 查询本机文件系统。

```y
generator int numbers(int stop) {
    int value = 0;
    while (value < stop) {
        yield value;
        value++;
    }
}

int main() {
    for (auto value in numbers(1_000)) {
        println(value);
        if (value == 2) { break; }
    }
    return 0;
}
```

生成器每次执行到 `yield` 就把该项交给循环，循环处理完才继续执行生成器。用 `break` 提前退出时会释放生成器里的局部资源。当前支持直接用作 `for-in` 的来源，能逐项产生数值、布尔值或文本。见 [逐行读取文件的可运行示例](manual%20book/examples/workbook/yield_lines.y)。

### 去重和成员查询

`using auto tagged = set(["梨", "桃", "梨"])?;` 得到两个不同值。也可以直接从整数数组或切片创建集合，用 `sets::IntSet()` 或 `sets::TextSet()` 创建空集合。

`len(tagged)` 读元素个数，`"梨" in tagged` 检查成员。`tagged.add("杏")?` 在插入新成员时返回 `true`，重复时返回 `false`。`remove` 报告该值此前是否存在，`clear()` 清空集合。

`for (auto item in tagged)` 遍历进入循环时的快照。集合的迭代顺序由内部存储决定。如果需要排序，先取 `values()?`，再根据元素的类型用列表排序。文本集合保持原始大小写和 Unicode 拼写。

### 拆分和拼接文本

`"梨🍐" * 3` 会重复整段文本，`3 * "梨🍐"` 也可用。零次或负数次得到空文本。需要处理分配错误时，可以用 `using auto repeated = text::repeat(value, count)?;` 取得独立的文本。

```y
using auto fields = split("苹果,梨,桃", ",")?;
using auto label = fields.join(" / ")?;
println(label.view());  // 苹果 / 梨 / 桃
```

`split(source, separator)` 可直接调用，返回保存全部字段的文本列表。分隔符不能为空，相邻或末尾的分隔符会产生空字段。空输入拆分出一个空字段。`split("梨:桃:杏", ":", maxsplit=1)?` 得到 `梨` 和 `桃:杏`，`maxsplit=0` 返回包含原文本的一项。`fields.join(separator)` 按顺序拼接，省略分隔符时直接连在一起。空列表拼接成空文本。两个结果都由其各自的 `using` 管理。要逐项读取长文本，可以用 `text::split(source, separator, maxsplit=1)` 返回的迭代对象。

不传分隔符时，`split("  苹果  梨\t桃 ")?` 按 Unicode 空白拆成三个字段，自动跳过空字段。`split(source,maxsplit=1)?` 只拆一次，第二个字段保留后面的空白。`maxsplit=0` 仅去掉开头的空白。可以用 `text::words(source)` 逐项读取，适合较长的文本。

`splitlines("甲\r\n\r\n乙\u2028")?` 得到 `["甲", "", "乙"]`。它识别 CRLF、CR、LF 和 Python 支持的其他 Unicode 换行符，保留中间空行，结尾的换行符不会额外产生一项。空文本返回空列表。用 `keepends=true` 可保留每行原来的换行符。只需顺序读取时，用 `text::lines(source, keepends=true)?` 得到迭代对象，`value()?` 取得的当前行可用到下次调用 `next()` 前。

`text::strip(source)?` 移除两端的 Unicode `White_Space` 字符。`lstrip` 和 `rstrip` 分别清理开头和结尾。传入 `characters="甲乙"` 可指定要移除的字符集合，空集合保留原内容。要移除一个完整的前缀或后缀，用 `text::removeprefix(source, "甲乙")?` 或 `text::removesuffix(source, ".txt")?`。这些接口及 `text::copy(source)?` 返回可独立保留的文本。

只在循环里用到这些字段时，直接遍历 `split` 的结果即可。调用在进入循环时执行一次，列表在退出循环时自动释放。

```y
for (auto field in split("苹果,梨,桃", ",")?) {
    println(field);
}
```

### 列表推导式

```y
result::Status main() {
    auto doubled = [score * 2 for score in [8, -1, 5, 0] if score > 0];
    println(doubled.sum());  // 26
    return result::success();
}
```

写法是 `[表达式 for 元素 in 来源 if 条件]`，`if` 可以省略。来源求值一次，筛选通过后才计算表达式，结果保留遍历顺序。元素类型从表达式推导，即使全部被筛掉也会得到对应类型的空列表。表达式可以产生数值、布尔值、文本或可复制的记录。

`auto` 声明的推导式结果会像 `using auto` 一样在作用域结束时自动释放，也可以显式写 `using auto`。写入列表可能失败，因此推导式可用于显式返回 `Result` 或 `Status` 的函数，也可写在 `try` 块中。推导式中的迭代变量只在方括号内可用。

见 [数值筛选和文本清洗的可运行示例](manual%20book/examples/workbook/list_comprehensions.y)。

### 求和、极值和布尔判断

- `sum(values)`、`min(values)` 和 `max(values)` 接受数值数组或切片。比如 `sum([2, 4, 6])` 得到 `12`。列表可直接用 `scores.sum()`、`scores.min()` 和 `scores.max()`。
- 空列表或空数值切片的和为零。极值返回 `Option<T>`，空集合返回 `None`，可用 `max(values).value_or(0)` 提供备用值。和与极值沿用元素的数值类型。
- `any(flags)` 判断布尔数组或切片中是否有真值，`all(flags)` 判断是否全为真。空切片的 `any` 为 `false`，`all` 为 `true`。

## 类型推导

`auto` 从初始化表达式推导变量类型。可以用于全局变量、局部变量和字段。字符串字面量会得到包含结尾零的整数数组。通过另一个对象或固定长度数组初始化时，会复制所有字段或元素，并保留类型和数组维度。变量声明中的数组字面量可推导元素类型和各维长度，元素按书写顺序求值。

`#include <result.y>` 提供 `Result<T>`。使用 `ok(value)` 表示成功，通过 `err<T>(code)` 返回带整数错误码的失败。一个显式返回 `Result` 的函数可在调用后写 `?`，成功时取得值，失败时执行当前函数的 `defer` 并返回该错误。

```y
#include <result.y>

Result<int> divide(int total, int divisor) {
    if (divisor == 0) { return err<int>(7); }
    return ok(total / divisor);
}

Result<int> double_share(int total, int divisor) {
    auto share = divide(total, divisor)?;
    return ok(share * 2);
}
```

在函数或方法中，`try { ... } catch (result::Error error) { ... }` 可就地处理错误。`try` 内的 `?`
遇到失败会执行所退出作用域中已登记的 `defer` 和 `using` 清理，再把错误交给最近的 `catch`。

如果 `try` 与 `catch` 的所有可达路径都返回值，函数可以在该语句处结束。`while(true)` 中的返回和跳出也会计入检查。循环存在可达的 `break` 时，循环结束后仍需提供返回值。

可以用 `assert condition;` 检查程序中应当恒成立的条件，或用 `assert condition, message;` 添加一条文本说明。条件只求值一次，短路规则与 `if` 相同。条件为假时才计算消息，然后向标准错误输出诊断，进程以状态码 1 退出。省略消息时，诊断会显示条件。直接运行源码或用 `--native-debug` 构建时，诊断也会显示源码位置。括号形式写成 `assert (condition);`，保留关键字后的空格。

```y
int main() {
    int total = 2 + 3;
    assert total == 5, "总数应是 5";
    println(total);
    return 0;
}
```

这段程序输出 `5`。对用户输入等调用者可以处理的失败，可用 `Result<T>` 返回错误。

`?` 后面可以继续取字段、调用方法或使用下标。例如 `document.root()?.get("rows")?.at(-1)?` 依次取根值、字段和最后一个数组元素，遇到错误就立即传播。中间步骤取得的是拥有资源时，先用 `using auto` 把它绑定到局部变量。
处理块可以读取 `error.code` 和 `error.message`，执行后继续运行。没有失败时直接跳过处理块。

```y
import std.result as result;

result::Result<int> read_setting() {
    return result::err_with<int>(7, "缺少配置");
}

int main() {
    int value = 10;
    try {
        value = read_setting()?;
    } catch (result::Error error) {
        out(error.message);
        out("\n");
    }
    outnum(value);
    return 0;
}
```

示例先输出「缺少配置」，再输出默认值 `10`。在 `catch` 内用 `?` 会继续传播给外层
`try`，或按函数声明返回 `Result`。错误消息如果引用了动态文本，其所有者要至少活到处理结束。
整数除零和数组越界仍通过运行时诊断报告。

在全局或函数内声明 `auto transform = &twice<real>;` 会保留函数的参数和返回类型，可直接写 `transform(1.25)`，也可以传给匹配的 C/C++ 回调。赋值可以换成签名相同的函数，调用时需提供全部参数。需要整数地址时，可显式写 `int address = &twice<real>;`。

函数和方法也可以返回这类值。例如 `auto make_transform() { return &twice<real>; }`，调用侧可以直接写 `make_transform()(1.25)`，也可以把返回值存进 `auto` 变量。返回的函数必须有匹配的参数和返回类型，每条执行路径都需要返回一个函数值。

返回对象或定长数组的函数也可以保留为带类型的函数值。例如 `auto load = &read_report;` 会携带完整签名，由调用方准备返回值的空间。

`auto apply(auto fn, auto value) { return fn(value); }` 可接收函数值并保留签名。例如 `apply(&twice<real>, 1.25)` 会按 `twice<real>` 的实参和返回类型检查调用。方法、默认实参和向另一个 `auto` 参数转发函数值也使用同样的推导规则。

具名泛型也可以从按值传入的函数推导签名。例如 `F identity<F>(F fn) { return fn; }` 会保留 `identity(&twice<real>)` 的完整签名，可直接写 `identity(&twice<real>)(1.25)`。多个参数使用同一个泛型类型时，可以传入签名相同的不同函数。

`ref auto` 或具名泛型引用可以引用已经保存的函数值。通过可写引用换入新的函数时，参数和返回签名必须匹配。`const ref auto` 可以读取并调用函数值。

在文件或命名空间中可以写 `using Temperature = real;` 和 `using Reading = records::Entry<real, 3>;`。别名保留原类型的值、字段和方法。类的别名也能用于构造，例如 `Reading(2.5)`。

在函数中可以用 `using auto file = fs::open("data.bin")?;` 管理资源。获取成功后，Y 会在当前作用域退出时调用对象公开的 `void close()`，多个资源按获取顺序的逆序关闭。适用的退出方式包括 `return`、`break`、`continue` 和传播错误的 `?`。作用域内通过绑定调用对象方法，编译器会阻止复制、取地址和手动调用 `close()`。

`import std.fs as fs;` 提供只读文件接口。`fs::open` 接收字面量或字符数组切片。`file.read(buffer)` 接收整数数组或可写整数切片，按其长度读取，返回实际读取的字节数。每个整数存储一个字节值，读到文件尾返回 `0`。

`std.option` 的 `Option<T>` 支持 `option.value_or_else(&read_default)`。只有缺少值时才会调用无参函数 `read_default`，已有的零、空文本和 `false` 都会原样返回。文件和标准输入返回的 `OptionalText` 也支持这个方法。

`auto parts = fs::path_parts("reports/summary.v2.txt")?;` 解析路径，随后可用 `parts.parent()`、`parts.name()`、`parts.stem()` 和 `parts.suffix()` 取得路径的各部分。尾部的分隔符会被跳过，`.env` 这类点文件没有后缀。Windows 识别盘符和 UNC 根目录。解析只使用文本，读取结果时用 `using auto` 管理返回的文本缓冲区。

`auto item = fs::info(path)?;` 查询路径是否存在、是否为文件或目录、文件字节数和最后修改时间。用 `item.modified_millis()` 读取 Unix 时间毫秒。符号链接按 `is_other()` 分类，指向缺失目标的链接也算存在。单独判断存在时可写 `fs::exists(path)?`。

`fs::crc32("data.bin")` 使用 8 KiB 的紧凑缓冲区处理整个文件。`file.crc32()` 从当前文件位置读取至文件尾。模块可以用 `import std.result as result;` 共享 `result::Result<T>`、`result::Error`、`result::ok` 和 `result::err`。

只有成功或失败的操作可以返回 `result::Status`，并用 `result::success()` 或 `result::failure(code)` 结束。调用处写 `commit()?;` 传播错误，成功后继续执行。

`std.io` 的 `println` 可以直接打印并换行。它接受 `text`、`int`、`real` 和 `bool`，例如 `io::println(1.25)` 输出 `1.25`，`io::println(false)` 输出 `false`。实数沿用 `outnum` 的格式。调用 `println()` 可输出一个空行。包含旧版 `stdio.y` 的程序也能直接使用这些带参数的默认重载。已有整数数组中的字符可用 `println_text` 输出。

`using auto line = io::read_line()?;` 从标准输入读取一行文本。`line.is_some()` 区分读到空行和输入结束，`line.value()?` 取得内容。换行接受 LF、CRLF 和 CR，文本中的零字节会保留。每行默认最多 16 MiB，可用 `maximum` 设置字节上限。超长行或编码错误会返回错误并消耗这一行，下一次读取从下一行开始。

`text name = "你好 🍎";` 声明 UTF-8 文本。`len(name)` 统计 Unicode 码点，`byte_len(name)` 统计字节。`out(name)` 输出完整文本。`==` 和 `!=` 比较内容。可在 `text` 参数、返回值和赋值中使用字面量。文本字面量支持 `\n`、`\0`、`\xNN`、`\uNNNN` 等转义。字符、文本和字节字面量也接受 `\a`、`\b`、`\f` 和 `\v`。

可以直接写 `auto greeting = "你好，" + name;`，结果推导为 `text`。`greeting += "!"` 拼接后更新变量，先前取得的文本仍可在其作用域内读取。`greeting[-1]` 取得最后一个码点组成的文本。`[start:stop]` 复制一个区间，右边界不包含在内。边界可省略、可为负数，超出范围会裁剪。`[start:stop:step]` 还支持指定步长，例如 `greeting[::2]` 和 `greeting[::-1]`。单下标越界和零步长会报告错误。

括号中的文本字面量也可以切片，例如 `("梨桃李")[::2]` 得到 `梨李`。步长和起点可以是局部变量，例如 `greeting[start::step]`。如果同一拼写也能解析成命名空间下标，使用 `greeting[(start)::step]` 明确指定切片。

动态拼接和切片的结果由编译器在局部作用域内管理，可以直接传给 `println`、`len` 或接受 `text` 的函数。需要跨函数交出新分配的文本时，可返回 `text::concat` 或 `text::slice` 提供的拥有结果。见 [文本运算示例](manual%20book/examples/workbook/text_operators.y)。

文本可以直接用 `<`、`<=`、`>` 和 `>=` 比较。比较按书写顺序求值，每侧计算一次。第一个不同码点决定顺序，以相同文本开头时较短的一侧在前。`text::compare(left, right)` 返回 `-1`、`0` 或 `1`。

`std.text` 的 `decimal` 和 `concat` 返回拥有缓冲区的 `OwnedText`。用 `using auto` 管理它，再通过 `view()` 把内容传给接受 `text` 的接口。视图在拥有者释放前有效。错误信息可用 `result::err_with<T>(code, message)` 或 `result::failure_with(code, message)` 设置。跨作用域传播的错误消息可以使用字面量。

`io::print_format("{name} 共 {count} 条", name="笔记", count=3)?;` 和 `strings::format()` 都支持字面量模板中的命名占位符。相同名字可在模板里出现多次，实参表达式只按书写顺序求值一次。可同时使用 `{}`，它依次取命名实参之前的位置实参。

`using auto changed = strings::replace(source, old="旧", replacement="新", count=2)?;` 从左到右替换最多两处互不重叠的匹配，结果通过 `changed.view()` 读取。省略 `count` 或传入负数会替换所有匹配，传入零会复制原文本。空的 `old` 在文本开头、每两个 Unicode 码点之间和结尾匹配。

别名也可以带泛型参数，例如 `using Reading<T> = records::Entry<T, 3>;`。写 `Reading<real>(2.5)` 构造对象。泛型函数可从底层类型推导参数，例如 `T read<T>(Reading<T> item)` 可从 `Reading<real>` 实参推导 `T`。

```y
auto total = 2 + 3;
auto message = "你好";
auto copy = message;
auto matrix = [[1,2],[3,4]];
auto secondRow = matrix[1];

auto add(int left,int right){
    return left + right;
}

auto result = add(total,7);
```

当赋值的一侧是 `auto` 推导出的对象、数组或数组中的一行时，两侧的类型和维度必须匹配。赋值会复制所有字段或元素。也可以写 `secondRow = [secondRow[1],secondRow[0]];`，编译器会先求出右侧的所有元素，再更新左侧数组。

`auto [first, second] = pair;` 按声明顺序解构记录字段，也可以解构固定长度数组。右侧只求值一次，新变量复制各自的值并保留类型和形状。位置数量须等于字段数量或数组第一维长度。可在任意位置写 `_` 来跳过该项。绑定字段时遵循其访问权限。

`len(matrix)` 返回第一维的长度，`len(matrix[0])` 返回这一行的长度。它也适用于显式声明的固定长度数组。对字符串数组，长度包含末尾的零。用 `ref` 声明的固定维度数组参数也可直接取长度。用户程序可以定义自己的 `len` 函数。

`for(auto item in values)` 按下标顺序遍历固定长度数组。多维数组每次取出一行或一个子数组。循环变量在循环内部可见，修改它只会改变当前这份副本。可以用 `break` 和 `continue` 控制循环。

需要下标时可以写 `for(auto index, item in values)` 或 `for(auto index, auto item in values)`。`index` 从零开始，在循环体中只读。`for(auto index, ref item in values)` 则可通过 `item` 修改原数组元素。

用 `for (auto [name, value] in rows)` 可以在每次迭代时按位置解构一行。它适用于多维数组和可复制的记录，也可以写成 `for (auto [name, value] in zip(names, scores)?)` 或遍历 `dictionary.items()?`。变量只在循环内可见，可用 `_` 跳过任意一项。

需要修改原数组时，可以写 `for(ref item in values){item += 1;}`。引用同样可以指向原数组中的对象或子数组。

参数写成 `int values[]` 时，函数可以接收不同长度的一维数组，也可以接收多维数组中的一行。例如 `int first(int values[]) { return values[0]; }`。调用时传数组，函数内可以用 `len(values)` 取长度，也可以按下标或用 `for(ref item in values)` 修改原数组。

`auto part = slice(values, 1, 3);` 从下标 1 开始取三个元素。切片引用原数组，修改 `part` 的元素会写回 `values`。也可以直接传入 `sum(slice(values, 1, 3))` 或读取 `slice(values, 1, 3)[0]`。起点与长度会经过边界检查，长度为零的切片可取长度和遍历。

一维数组和已有切片也可以写 `values[1:4]`，右边界 4 排除在外。两端可省略，也能写负下标。越界的端点会裁剪，起点在终点之后时得到空切片。切片沿用原数组的可写性，`const` 数组产生只读视图。可以继续写 `values[1:4][0]` 读取切片的第一个元素，也可以写 `values[1:][1:3]` 从切片取得更窄的视图。下标从当前切片的开头算起。

用 `const int values[]` 可以声明只读切片参数。可以取长度、读元素、按值遍历，也可以转发给其它只读参数或 C/C++ 的只读数组绑定。从只读切片取出的子切片也保持只读。对象元素可以调用 `const` 方法，也可以用 `auto copy = values[index];` 复制后再修改。

`#include <slices.y>` 提供 `copy_slice`、`fill_slice`、`sort_slice` 和有序区间查找。它们从数组或切片取得长度，例如 `sort_slice(slice(values, 1, 3));`。复制允许两段重叠，目标太短时返回 `-1` 并保留原数据。

同一个库也提供 `text_length`、`text_compare`、`text_copy`、`text_append`、`print_text` 和 `print_line`。这些函数读取到第一个零字符或切片末尾。复制和追加会写入结尾零，空间不足时保留目标。可以直接写 `parse_int_text("42", &value)`、`parse_real_text("1.25", &measurement)` 或 `format_real_text(measurement, buffer)`。

`#include <number_buffer.y>` 提供在运行时增长的 `NumberBuffer<T>`。`IntBuffer` 和 `RealBuffer` 分别是整数和实数版本。调用 `open()` 创建空缓冲区，随后可用 `append(value)` 添加单个元素，或用 `extend(values)` 批量追加数组或切片。用 `get(index, &value)` 和 `set(index, value)` 访问单个元素，用 `read(start, output)` 和 `write(start, values)` 批量传输。传输成功返回处理的元素数，失败返回 `-1`。每个缓冲区最多容纳 33,554,432 个元素。用 `defer buffer.close();` 释放资源。对象副本共享缓冲区句柄，关闭其中一个会使其它副本失效。

数组字面量可以直接作为实参，例如 `mean_real([1, 2, 3])`。参数的元素类型为 `real` 时，字面量中的整数会转换为 `real`。

函数和方法可用 `auto` 推导标量返回类型，并支持调用后定义的函数。返回分支同时有整数和小数时推导为 `real`。递归调用需要能从返回表达式里确定类型。

完整示例见 [automatic_types.y](examples/automatic_types.y)，可在 VM 和原生程序中运行。

函数和方法可以写出对象返回类型，例如 `Point make_point(real x, real y)`。函数内写 `return point;`，调用侧可用 `auto point = make_point(1.25, 2.5);`，也可赋给现有的 `Point` 对象。返回值是独立副本，复制发生在 `defer` 执行之前。参见 [对象返回示例](examples/object_returns.y)。

类的方法可以访问写在方法之后的字段，也可以在方法内创建本类对象。字段仍按声明顺序初始化。

用 `private` 声明只供本类使用的字段或方法，例如 `private int balance;`。本类的方法也可访问同类型其他实例的私有成员。类对外提供的成员可以写 `public`，省略可见性时默认为公开。

`real read() const { return value; }` 声明一个只读方法。方法里可以读取当前对象的字段，也可以调用当前对象的其它 `const` 方法。编译器会检查通过字段名或 `this` 修改对象的操作。

用 `Point(3, 4)` 可以直接创建对象。例如 `auto p = Point(3, 4);` 或 `outnum(Point(3, 4).distance());`。构造表达式先计算实参，再初始化字段，最后调用类的 `void init(...)`。没有 `init` 的类可用无参构造，例如 `Point()`。泛型类也可直接构造，例如 `Box<real>(1.25)`。

如果 `class Box<T>` 的构造方法为 `void init(T value)`，`Box(1.25)` 会从实参推导出 `Box<real>`。多个类型参数可以分别从构造实参推导，命名空间中的泛型类也支持这种写法。构造实参无法确定所有类型参数时，可以用 `Box<real>(...)` 明确指定。

`int measure(Point point)` 按值接收对象，函数内对参数的修改作用于本次调用的副本。对象返回值也可以直接传入，例如 `measure(make_point(1.25, 2.5))`。需要修改调用方对象时，声明 `ref Point point` 并传入 `&point`。

向 `ref` 参数传入 `&value` 时，编译器会核对类型和数组形状。例如 `ref Point` 可以接收 `&points[index]`，`ref int` 可以接收 `&numbers[index]`。

函数或方法内可用 `ref auto chosen = points[index];` 引用已有元素，也可写明类型，例如 `ref Point chosen = points[index];`。下标只求值一次，通过 `chosen` 修改字段会更新原对象。也可以引用定长数组的一行，例如 `ref auto row = matrix[index];`。

用 `const ref Point point` 声明只读参数，调用时可直接传原变量或数组元素，也可写 `&point`。`const ref auto chosen = points[index];` 创建只读的本地引用。只读引用可以继续传给其它只读参数，引用对象时可以调用 `const` 方法。

对象和固定长度数组可用条件表达式选择，例如 `Point chosen = (ready) ? first : second;`。两个分支需要相同的类型和维度，只有选中的分支会求值。初始化和赋值会复制整个值。

函数和方法也可以按值返回定长数组。例如 `real[3] sample() { return [1, 2.5, 3]; }` 返回三个 `real` 元素。也可以返回相同类型和维度的局部数组，或用 `int[3] label() { return "中A"; }` 返回包含结尾零的字符串。调用方可写 `auto values = sample();`，数组长度仍可用 `len(values)` 读取。

`auto` 返回类型也能推导对象和数组，例如 `auto snapshot() { return this; }` 和 `auto sample() { return [1, 2.5, 3]; }`。函数的返回分支需要给出相同的对象类型或数组形状。调用写在定义之前时，编译器也会先解析返回的对象类型和数组维度，再检查字段、下标和 `len`。

带明确目标类型的算术表达式可以补全泛型调用尚未确定的返回类型。例如 `real result = initial() / 2;` 可以将无参泛型 `T initial<T>()` 的 `T` 推导为 `real`。显式类型实参和从调用参数得到的类型优先，例如 `initial<int>() / 2` 仍按整数除法执行。

可以直接读取返回值的字段和元素，例如 `make_point(1.25, 2.5).x` 或 `sample()[1]`。多维数组也可以取某一行，或者写 `matrix()[row][column]`。函数和每个下标各求值一次，数组下标会检查边界。

对象返回值也可接着调用方法，例如 `make_point(1.25, 2.5).snapshot().x`，数组中的对象可写成 `make_points()[0].snapshot()`。

## 布尔值

`bool` 保存 `true` 或 `false`。变量、函数参数、返回值和数组元素都可以声明为 `bool`。`auto enabled = true;` 会推导出 `bool`。

给 `bool` 传入数值时，整数零和浮点正负零转换为 `false`，其他数值转换为 `true`。`!enabled` 取布尔反值，`&&` 和 `||` 只在需要时计算右侧。`outnum` 把布尔值打印成 `0` 或 `1`，`<stdio.y>` 中的 `print_bool` 打印 `false` 或 `true`。

## 浮点数

`real` 是 64 位浮点类型。带小数点或十进制指数的字面量（如 `1.25`、`.5` 和 `3e-2`）会推导为 `real`。数字之间可写下划线，例如 `1_000.25`。四则运算和比较可以混用整数和浮点数，计算时会把整数转成浮点数。`outnum` 按十进制打印浮点值。

```y
auto samples = [1.25, 2.5, 3.75];
real total = 0;
for(auto value in samples) {
    total += value;
}
outnum(total / len(samples));
```

`to_real(value)` 可显式转为浮点数，例如 `to_real(3) / 2` 得到 `1.5`。`to_int(value)` 向零截断并检查整数范围。用 `real_bits(value)` 和 `real_from_bits(bits)` 可在浮点值和它的 64 位整数位模式之间转换。

可以在数组字面量中混用整数和小数，例如 `auto samples = [1, 2.5, 3];` 会推导为 `real` 数组。条件表达式 `(condition) ? 1 : 2.5` 也会得到 `real`，只计算选中的分支。

条件表达式的一侧可以补足另一侧泛型调用缺少的类型。例如声明了 `T initial<T>()` 后，`auto value = (enabled) ? initial() : 0.5;` 会推导出 `initial<real>()`。已有的目标类型、显式类型参数和从调用实参推导出的类型仍然有效。两侧都缺少类型依据时，可以给变量写明类型，或在调用处指定泛型实参。

数组字面量也可以从已知的元素补足泛型调用。例如 `auto values = [initial() / 2, 1, 2.5];` 会按已知元素的共同类型 `real` 推导 `initial<real>()`，元素仍按书写顺序求值。嵌套数组可以从另一行取得元素类型和长度。如果各个元素都缺少推导依据，需给数组声明类型或在调用处补上泛型实参。

`#include <real.y>` 提供 `parse_real(text, count, &result)`，可从文件或标准输入读出的文本中解析一个十进制数。允许首尾 ASCII 空白、正负号和十进制指数。成功返回 `1` 并写入 `real` 结果，格式错误或溢出时返回 `0`，保留原值。`count` 是字段长度，使用 `len(text)` 计算字符串字面量的长度时要减去末尾的零。

日常解析可以用 `import std.text as strings;` 和 `auto value = strings::parse_real("1_024.5e-1")?;`，得到 `102.45`。输入可以是普通 `text`、切片或文件读出的文本视图。该函数返回 `Result<real>`，支持两端的 Unicode 空白和数字之间的下划线。格式错误、无穷大和上溢会返回错误。

`format_real(value, digits, text, capacity)` 将浮点值写成以零结尾的文本。`digits` 是有效数字数目，取值 `1` 到 `17`。函数返回写入的字符数，无效参数返回 `-1`，容量不足返回 `-2`，失败时保留原缓冲区。有限数使用 `17` 位有效数字格式化后可用 `parse_real` 恢复原值。

`real.y` 还提供 `sqrt_real`、`abs_real`、`floor_real`、`ceil_real` 和三个浮点分类函数 `is_nan_real`、`is_infinite_real`、`is_finite_real`。`real_to_f32_bits` 和 `real_from_f32_bits` 可在 `real` 与 binary32 位模式之间转换。

三角函数接收弧度，包括 `sin_real`、`cos_real`、`tan_real`、`asin_real`、`acos_real`、`atan_real` 和 `atan2_real(y, x)`。指数和对数函数包括 `exp_real`、`expm1_real`、`log_real`、`log1p_real`、`log2_real` 及 `log10_real`。还可以使用 `pow_real`、`hypot_real` 和 `fmod_real`，以及常量 `REAL_PI`、`REAL_TAU`、`REAL_E`。不同平台的数学库可能在有效数字的末位有差异。

`#include <statistics.y>` 可使用 `sum_real`、`mean_real`、`variance_real`、`stddev_real` 和欧氏范数 `norm_real`。这些函数接收 `real` 数组或切片。方差与标准差默认按总体计算，第二个参数传入 `1` 时按样本计算。没有足够数据时，均值、方差和标准差返回 NaN。

## 整数字面量

整数可以写成 `1000`、`0xff`、`0b1010` 或 `0o755`。各进制都允许在数字之间插入下划线，例如 `1_000_000` 和 `0xff00_ff00`。数组维度、下标和 `case` 标签也接受这些写法。非十进制字面量支持完整的 64 位位模式，例如 `0xffff_ffff_ffff_ffff` 表示 `-1`。

`std.math` 提供带检查的整数运算，可直接调用 `math::checked_add`、`checked_subtract`、`checked_multiply`、`checked_divide` 和 `checked_modulo`。它们返回 `Result<int>`。例如 `auto total = math::checked_add(18, 24)?;` 得到 `42`，也可用 `is_ok()` 就地处理失败。整数除法向下取整，余数为零或与除数同号。

`math::checked_power(base, exponent)` 计算整数幂，`checked_factorial(number)` 计算阶乘，`checked_gcd(left, right)` 和 `checked_lcm(left, right)` 分别求非负的最大公约数和最小公倍数。结果超出有符号 64 位整数范围时为 `-1`，除数为零时为 `-2`，负指数或负阶乘参数为 `-3`。

`#include <checked_math.y>` 提供接收可写结果位置的检查运算。`checked::multiply(a, b, &result)` 成功返回 `1`，失败返回 `0` 并保留已有的 `result`。该头文件还提供 `power`、`factorial`、`gcd` 和 `lcm`。

## IR 与原生后端

流水线为预处理、语法分析、IR 生成、标签解析，再进入 Python VM 或 C11 原生后端。原生后端把 IR 指令展开为 C，已知目标的分支生成直接跳转，包括主程序计数器的常量加减，以及以 EIP 为偏移的跳转。其余动态跳转通过分派表定位目标。Zig、GCC 或 Clang 负责编译及链接平台二进制。默认采用 `-O2`，可用 `-O0` 缩短调试构建，或用 `-Os` 优先缩小可执行文件。

`#include` 的诊断会显示引用处的文件、行号和列号，嵌套引用也会定位到相应文件。找不到或无法打开的引用会发出警告。使用 `--strict-includes` 可将这些警告提升为编译错误。引用文件的编码须为 UTF-8，可带 BOM。
用 `-I DIR` 或 `--include-dir DIR` 增加项目头文件目录，可按搜索顺序重复使用。
尖括号引用先搜索这些目录。双引号引用先搜索当前源文件的目录及运行目录，再搜索自定义目录。
`yc check program.y` 检查源码。在项目目录直接执行 `yc check` 会检查清单指定的入口文件。`yc check --from-ir program.ir` 检查手写 IR。
`yc check --native` 还会调用本机 C/C++ 工具链，验证头文件、函数签名和链接依赖。生成的临时程序会在检查结束后清理，适合在发布前检查绑定。
加 `--diagnostic-format json` 可把每条诊断作为一个 JSON 对象写到标准错误。现有脚本仍可使用 `--check` 和 `--check-native`。
对象包含 `severity`、`path`、`line`、`column` 和 `message`。行列从 1 开始，未知位置为 `null`。
检查命令不会执行应用。原生检查支持常规的 `--cc`、`--native-source`、`--native-lib` 和头文件选项。

`yc program.y --run-native` 编译后直接运行本机程序。可以重复加 `--arg VALUE` 传入参数，加 `-o PATH` 保留生成的程序。标准输入、输出和退出码由生成的程序处理。除零、数组越界等运行错误会显示对应的源文件和行号。直接以 `--target native` 生成程序时，可用 `--native-debug` 保留这些位置。

多个源文件和原生依赖可以写进 `yproject.toml`。下列项目用 `yc --project .` 构建，用 `yc --project . --run-native` 构建并运行，用 `yc --project . --check-native` 检查原生绑定。

```toml
[project]
source = "src/main.y"
target = "native"
output = "build/app.exe"
include_dirs = ["include"]
strict_includes = true

[native]
cpp_standard = 20
sources = ["native/api.cpp"]
cpp_headers = ["native/api.hpp"]
include_dirs = ["native"]
```

`--project` 接收清单文件或包含 `yproject.toml` 的目录。清单内的文件路径相对于清单目录。命令行可以覆盖入口、构建目标、输出路径、编译器和优化级别。切换目标时，默认把产物放在项目的 `output` 目录，也可以用 `-o` 指定。原生配置还接受 `compiler`、`c_headers`、`libraries`、`optimization`、`cache_dir`、`timeout`、`debug`、`windows_gui` 和 `gui_backend`。

可为同一项目维护调试和发布配置。命名配置覆盖基础清单里的同名设置，命令行仍可覆盖当前配置。

```toml
[profiles.debug.project]
output = "output/debug/app"

[profiles.debug.native]
optimization = 0
debug = true
```

```sh
yc doctor --project . --build-profile debug --check-native
yc --project . --build-profile debug
```

`yc doctor` 显示项目选中的 C/C++ 工具链、宿主目标和 libclang。加 `--check-native` 会分别编译和链接 C、C++ 探针，目标为本机时还会运行探针并校验输出。交叉构建只做编译和链接。加 `--json` 可把结果交给脚本，`nativeCheckMode` 记录此次检查包括哪些步骤。

`yc doctor --check-locks` 校验项目依赖的库和已锁定的 Y 环境。VS Code 中可运行 **Y: Check Project Locks** 查看结果。

Linux 上用 GCC 或 Clang 构建时，可用 `yc run --target native --sanitize address --sanitize undefined` 启用内存和未定义行为检查并保留源码行号。也可在构建配置的 `[profiles.debug.native]` 中写 `sanitizers = ["address", "undefined"]`。

原生项目构建默认在当前用户的缓存目录里复用 IR、项目原生源码和编译器生成的 C/C++ 适配代码。`--cache-dir`、清单的 `[native].cache_dir` 或环境变量 `Y_CACHE_DIR` 可以指定位置，`--no-cache` 可以在单次构建时关闭缓存。缓存会核对预处理后的源码，因此头文件和宏修改会触发重新编译。

运行虚拟机、检查源码和导出普通 IR 时也可用同一个显式缓存目录。例如，`yc run --vm --cache-dir .y/cache` 把编译结果保存在项目内。复用后仍会按当前文件内容报告错误位置和调用栈。

`yc init my-app --native` 创建默认构建为原生程序的项目，包含本地构建缓存和原生冒烟测试。进入目录后直接执行 `yc run` 或 `yc test`。

`yc init my-app --native --vscode` 同时生成 VS Code 调试配置。打开项目后可以选择原生或虚拟机调试。原生配置在 Windows 使用 Visual Studio 调试器，在 Linux 使用 LLDB。

只包含声明的源文件可以直接定义 `main()`，用 `yc run app.y` 运行。包含顶层执行语句的文件按脚本执行。项目可用 `[project]` 中的 `entry` 指定入口，单次运行也可用 `yc run --entry start app.y` 指定入口。

用 `yc build app.y` 把单个源文件编译为本机可执行文件，默认放在 `output/`。用 `-o` 指定文件路径。单文件需要项目里的头文件、链接库或其他配置时，可传入 `--project .`。

入口支持无参数的 `int main()`、`void main()`、`Result<int> main()` 和 `Status main()`。编译器初始化全局声明后执行入口。整数成功值作为进程退出码。`Status` 成功时退出码为 `0`。入口返回错误时向标准错误输出错误码，并以状态 `1` 退出。

在项目目录中，省略源文件时会读取项目清单的入口文件。例如 `yc --target ir` 可直接导出当前项目的 IR。

`yc init my-app` 创建可直接运行的应用及一个冒烟测试。`yc test --project my-app` 执行清单中的 `[tests]`。测试可配置 `source`、`target`、`args`、`stdin`、`stdout`、`stderr`、`status` 和 `timeout`。编译错误会单独报告。

`yc run` 按当前项目配置运行程序。`yc run --native` 运行本机程序，`yc run --vm` 使用虚拟机。`yc run --staged` 在临时应用目录中按交付时的文件结构运行，使用清单声明的资源文件和动态库。在 `--` 后传入程序参数，例如 `yc run --native -- input.txt --verbose`。用 `-o` 可保留普通运行生成的原生程序或 VM 的 IR 文件。

使用固定签名的 C 绑定时，可以直接运行 `yc run --vm app.y --vm-library ./numbers.dll`。Linux 上同样传入本地 `.so`。`yc test --vm-library FILE` 会把同一库交给项目中的 VM 用例，可以与覆盖率选项一同使用。[VM 动态库示例和支持的类型](docs/VM_FFI.md)

`yc test --list` 列出匹配的用例。`target = "both"` 或 `yc test --target both` 会分别验证 VM 和本机原生程序。独立用例可用 `--jobs 4` 并行执行。

需要逐字节验证时，可把 `stdin_file`、`stdout_file` 或 `stderr_file` 写成相对于项目目录的路径。同一个流在文本配置和文件配置中选一种。文件配置会保留原始的换行和零字节，输出不同时会显示首个不同的字节下标。下面的用例用二进制文件提供输入，同时要求标准错误为空。

```toml
[tests.roundtrip]
source = "roundtrip.y"
target = "both"
stdin_file = "fixtures/input.bin"
stdout_file = "fixtures/output.bin"
stderr = ""
```

VS Code 的测试面板可以发现项目用例、打开测试源码、运行单个用例并查看结果。命令行可用 `yc test --describe` 查看 JSON 格式的用例、源码和运行目标，`--exact` 按原样匹配给出的测试名。

`yc test --watch` 在项目、包含目录、测试数据或直接原生输入发生变化后重跑选中的测试。可与 `--target both` 和 `--jobs` 一起使用。加 `--json` 时，每轮会输出一行测试结果。用 Ctrl+C 停止。

在持续集成中可以用 `yc test --locked --junit reports/y-tests.xml` 生成 JUnit XML。测试失败时仍会生成报告，并返回非零退出状态。

用 `yc test --coverage reports/coverage.info --jobs 4` 合并所选 VM 用例的源码行覆盖率。单次运行可用 `yc run --vm app.y --coverage reports/app.info`。报告包含已执行和未执行的可定位源码行，包括依赖文件。运行失败时，已收集的行计数仍可用于定位。已保存的 IR 可在导出时加 `--debug-symbols` 保留覆盖率需要的源码位置。[LCOV 格式](https://github.com/linux-test-project/lcov/blob/master/docs/man/geninfo.rst#tracefile-format)

用 `yc doctest "manual book"` 执行手册中标记过的示例，并逐行核对记录的标准输出。标记格式为 `% yc-doctest: examples/example.y => observations/example.txt`。用 `--target both --cc cl` 可在 Windows 上同时核对虚拟机与 MSVC 原生程序。用 `--timeout 180` 则允许每个示例在每种运行方式中最多花 180 秒完成编译和运行。

用 `yc doctest "manual book" --list` 查看示例路径。只修改了 JSON 章节时，可运行 `yc doctest "manual book" --match "*json*.y" --target both`。可重复传 `--match` 选择不同示例。

### 本地库

库目录中的 `yproject.toml` 用 `[library]` 声明 `name` 和 `version`。默认从该目录的 `lib/` 搜索 Y 源码，也可用 `[project].include_dirs` 指定。库可以在 `[native]` 中携带额外的头文件、源码和链接库。

```toml
[dependencies]
measure = { path = "../measure", version = "1.2.0" }
```

本地路径也可以接受版本范围，例如 `version = "^1.2.0"`。Y 检查该路径实际声明的版本，
并在 `y.lock.json` 中记录实际版本与内容校验值。允许的范围写法与镜像依赖一致。

`yc init ../measure --library` 创建本地库，`yc lib add ../measure` 把其路径和版本加入当前清单。`yc lib list` 列出依赖，`yc lib tree` 查看库之间的关系。`yc lib lock` 写入 `y.lock.json`。`yc --project . --locked` 构建前核对锁定版本和本地文件内容，也可只执行 `yc lib check`。

新库声明了可导入的模块，并带一个 `yc test` 可直接运行的冒烟测试。应用添加库后可以写 `import measure;`。生成的模块名采用 Y 标识符，例如库 `measure-utils` 对应模块 `measure_utils`。库目录仍提供原来的 `#include <measure.y>` 入口。

### 模块导入

应用项目或库可以在 `yproject.toml` 中声明模块。打包库时，模块源码随 `.ylib` 发布。

```toml
[modules]
numbers = "lib/numbers.y"
```

模块文件用 `export` 标记公开声明。

```y
export int twice(int value) {
    return value*2;
}
```

应用可以导入本项目或直接依赖里的公开模块。

```y
import numbers;
import std.io as io;
io::println(numbers::twice(21));
```

用 `as` 选择调用时使用的模块名。两个依赖公开同名模块时，可以用 `import "package-name"::numbers as nums;` 指定包。C/C++ 声明可保留在模块内部，应用通过 `export` 的 Y 函数调用它们。编辑器可以补全模块名和导入模块的公开声明，并跳转到这些声明。

`yc lib why 库名` 会显示从每个相关直接依赖到指定库的一条最短路径。加 `--json` 可在脚本中读取路径。VS Code 的 **Y Libraries** 中也可右键查询。

用 `yc lib pack --project ../measure -o measure.ylib` 将库和本地传递依赖打包，可在另一台机器上运行 `yc lib add measure.ylib`，再锁定并构建项目。库清单中的路径用正斜杠书写，并相对于清单所在目录。安装时会核对包内文件的 SHA-256。多个包依赖同一份库时，版本和内容一致就会复用。

`yc lib add --update measure.ylib` 可升级项目中已声明的库。`yc lib remove measure` 移除直接依赖。修改依赖后，用 `yc lib lock` 更新项目锁文件。

`yc lib index packages --bundle measure.ylib --bundle report.ylib` 在 `packages/` 写入版本目录和按 SHA-256 命名的库包。归档集中放在 `dist/` 时，可以改用 `yc lib index packages --bundle-dir dist`。直接用 `yc lib search measure --index packages` 查询版本，用 `yc lib add measure@1.2.0 --index packages` 安装指定版本。也可以把同一个目录发布到静态 HTTP(S) 镜像，并将 `--index` 的值换成镜像地址。安装会核对包的摘要、名称和版本，之后可用 `yc lib lock` 锁定依赖。

`yc lib add measure --index URL` 选择镜像中最高的稳定 SemVer 版本。预览版和同一版本的不同构建可以用完整的 `名称@版本` 指定。

`yc lib add "measure@^1.2.0" --index URL` 选择 1.2.0 起的同一主版本，`"measure@~1.2.0"` 限制在同一主次版本。`^0.2.0` 选择 0.2 系列，`^0.0.3` 只匹配 0.0.3。用 `"measure@>=1.2.0, <1.5.0"` 可以同时指定上下限。如果较新的版本与项目已有的传递依赖冲突，Y 会继续尝试约束内的较低版本。项目清单和锁文件记录实际选中的精确版本。

在新机器上保留项目清单和 `y.lock.json`，然后运行 `yc lib sync --bundle measure.ylib --bundle report.ylib`，可离线恢复已锁定的库包和包内的传递依赖。命令核对每个包的 SHA-256，恢复后可直接运行 `yc --project . --locked`。

如果锁定库已经安装但文件或目录损坏，可以用 `yc lib sync --repair --bundle-dir dist` 恢复。`dist` 放原来锁定的 `.ylib`，也可通过 `--index` 从镜像取回。被替换的内容保存在项目的 `.y/library-backups/`，锁文件继续记录同一套库版本与摘要。

库锁会列出恢复所需的全部库包，即使同一个传递库出现在多个包中。旧格式的锁文件仍可校验或恢复，下一次执行 `yc lib lock` 会写入当前格式。

团队可以在静态 HTTP(S) 镜像里用 `<SHA-256>.ylib` 命名库包。运行 `yc lib sync --index https://packages.example.org/y` 会下载缺失的锁定包，并核对内容后再安装。

`yc lib fetch -o dist` 可以从镜像下载锁定的库包，交给离线机器。把编译器 wheel 放在同一个目录，就能运行 `yc sync --from-directory dist` 恢复项目中的锁文件。VS Code 的 **Y: Restore Locked Project from Directory** 也支持使用这个目录。命令按锁文件的校验值匹配需要的文件，无需连接镜像。

如果项目使用固定库来源，可以在 `yproject.toml` 的 `[registry]` 下设置 `index = "https://packages.example.org/y"` 或 `index = "../packages"`。配置中的相对目录以项目清单所在目录为起点。命令行的 `--index` 可以临时覆盖配置，其相对目录以当前工作目录为起点。

`yc lib outdated` 读取镜像目录，列出从库包安装的直接依赖及其最新稳定版本。加 `--json` 可在脚本中读取结果。选定版本后，运行 `yc lib add 名称@版本 --update` 检查依赖图并更新清单，再执行 `yc lib lock`。

几个库需要一起更新时，可用 `yc lib upgrade measure@2.0.0 report@1.1.0`，也可以使用版本范围、只写库名，或传入本地 `.ylib`。Y 按指定顺序为这些库优先选择更新的稳定版本，在多个版本可选时会尝试能共存的组合。找到组合后一次写入清单，用 `yc lib lock` 记录新的版本和校验值。

升级前可以运行 `yc lib upgrade measure report --dry-run`。工具会验证依赖并显示所请求的库将选用的版本，项目清单、锁文件和已安装的库保持原样。加上 `--json` 可用脚本读取每个候选的 `name` 和 `version`。

项目和库包都可以用省略 `path` 的形式声明镜像依赖。下面的声明允许报表库使用 `measure` 1.2 系列中的兼容版本。

```toml
[dependencies]
measure = { version = "~1.2.0" }
```

`yc lib lock --index URL` 汇总整个依赖图的要求，为每个库选择一个兼容版本并写入锁。清单和命令行都支持精确版本、`^`、`~`、`>=`、`>`、`<=` 和 `<`。逗号分隔的条件必须同时成立。范围默认选择稳定版本。写 `>=1.2.0-rc.2, <1.2.0` 可选择 1.2.0 的候选版本，`rc.10` 排在 `rc.2` 之后。范围提到某个预发行版本时，只开放与它同主、次、补丁版本的预发行候选。库包可以只携带自身与本地路径依赖，用它的清单保留镜像依赖范围。安装这类库时，`yc lib add 库名 --index URL` 同时解析依赖并更新锁。

普通 `yc lib lock` 优先沿用满足要求的锁定版本，`yc lib lock --update --index URL` 可以重新选择。冲突时会指出提出各版本要求的依赖链。如果最新版满足约束，但它的传递依赖有多个兼容的同版本构建，错误会指出需明确选择的库。可在项目依赖中用完整版本指定该构建。用 `yc lib fetch -o dist --index packages` 收集锁定的库包，再用 `yc lib sync --bundle-dir dist` 离线还原。

### 项目环境

`yc env create stable --wheel /path/to/y_compiler.whl` 从本地 wheel 安装 Y，并选中该环境。可用 `--python` 选择基础 Python。创建命令需要当前或基础 Python 提供 pip 22.3 或更新版本，安装时只读取指定 wheel。环境和 wheel 校验值记录在当前项目的 `.y/environments/`。

`yc env list` 显示环境和版本，`yc env use stable` 切换项目默认环境。`yc env run -- test`、`yc env run -- doctor --check-native` 和 `yc env run -- --project .` 分别在选中的环境中测试、检查编译器和运行项目。一次性运行其他环境用 `yc env run --name preview -- test`。

`yc env current` 显示当前环境及其 Python 路径。`yc env use --default` 取消项目环境选择，已安装的环境可以随时切回。

`yc env lock` 把环境名称、Y 版本、所用 Python 的精确版本和 wheel 的 SHA-256 写入 `y.env.lock.json`。把该文件放进项目，在另一台机器运行 `yc env sync --wheel /path/to/y_compiler.whl` 可离线重建环境。用 `yc env check` 检查当前项目是否已选中匹配的环境。

跨平台团队可以用 `yc env lock --python-minor` 允许同一 Python 大版本和次版本的不同稳定补丁版本，例如 3.12.3 和 3.12.4。Y 版本和 wheel 的 SHA-256 仍按原值校验。

`yc env create` 和 `yc env sync` 的 `--python` 可接收路径、可执行文件名或版本，例如 `--python 3.12`。恢复锁定环境时，Y 会先检查当前解释器，再查找 `PATH` 和已安装的 uv 管理的解释器。查找过程只使用本机已有的 Python。

锁定的环境已经安装时，直接运行 `yc env sync` 会校验并重新选中它。项目更新了锁文件时，`yc env sync --wheel` 会先在新目录验证环境，再切换到新版本。

团队把多个版本的 wheel 放在同一个目录时，可以用 `yc env sync --wheel-dir dist` 按锁文件中的 SHA-256 找到对应版本。CI 可以用 `yc env run --locked -- test --locked`，依次校验环境锁和库依赖锁，再运行项目用例。

从新目录恢复完整项目时，可以用 `yc sync --wheel-dir dist --check-native` 同时处理项目里的库锁和环境锁，并使用恢复的 Y 检查 C、C++ 工具链。配置镜像的项目可直接下载缺失的库包。离线时用 `--bundle 路径.ylib` 提供锁定包，每个包指定一次。VS Code 的 **Y: Restore Locked Project** 可执行相同的恢复流程。

如果团队镜像也保存编译器 wheel，可在 `[registry]` 下设置 `wheel_url` 为该文件的 HTTP(S) 地址，并保留原始 `.whl` 文件名。`yc sync` 或 `yc env sync` 会在需要重建时下载文件，核对 `y.env.lock.json` 的 SHA-256 后才安装。可用 `--wheel-url` 覆盖镜像地址，或用本地 wheel 离线恢复。

### 源码格式化

`yc fmt --write src/main.y` 按代码块和跨行括号调整缩进。`yc fmt --check src/main.y` 检查格式，可用于持续集成。用 `--indent` 选择空格数量，或用 `--tabs`。格式化保留预处理指令、宏续行、字符串、块注释以及原文件换行格式。

`yc fmt --check .` 可递归检查目录中的 `.y` 文件。扫描会跳过隐藏目录、链接以及 `build`、`dist`、`output` 和 `node_modules` 等生成目录。可通过文件路径单独指定这些目录中的源码。

### 编辑器

把 `.y` 文件关联到使用 `yc lsp` 的语言服务客户端，可获得成员补全、参数提示、定义跳转、文件大纲、工作区符号搜索和未保存缓冲区的编译诊断。服务会从最近的 `yproject.toml` 读取包含目录，并使用已在编辑器中打开的最新包含文件内容。

调用函数或方法时，补全会列出尚未提供的参数名。例如写到 `compute(width=4, he` 时，可选中 `height=` 并继续填写值。

VS Code 的 **Format Document** 使用同一格式化器，并遵循编辑器的缩进设置。

遇到未声明的函数、类或全局变量时，编辑器的快速修复可建议添加匹配的 `#include`。应用前会试编译修改后的源码，确认头文件确实可以使用。

**Find All References** 可以查找跨文件引用。**Rename Symbol** 支持参数、局部变量和工作区内声明的 Y 函数。改名函数会同时更新引用文件。编辑器会检查重命名前后的编译结果，并保留其他同名符号。

启用编辑器的内联提示后，可直接看到编译器为 `auto` 推导出的变量和返回类型，例如 `real[2][2]`、`int[]` 或 `fn(int) -> int`。遍历循环也会显示下标和元素类型，例如 `int` 和 `real[2]`。成员补全可以使用已推导的返回类型，例如分两行书写 `makeMeter()` 和 `.reading` 时。

编辑器的调试客户端可通过标准输入输出启动 `yc debug-adapter`。启动参数支持 `program`、`cwd`、`project`、`buildProfile`、`args`、`stdin` 和 `stopOnEntry`。VM 支持源码断点、条件断点、函数断点、日志点、运行时异常停点、逐步执行和调用栈。可在监视窗口展开 `samples[1].values[0]` 这样的数组和对象。日志点里的 `{value * 2}` 会在运行时计算表达式，可用 `{{` 和 `}}` 输出花括号。

VM 的工作线程也会出现在调试器的调用栈视图中。可在线程的断点或异常处查看局部变量，并按线程继续或单步运行。可在编辑器里为标量、数组元素或对象字段添加数据断点，在它的值发生变化时暂停。

调试值会把 `Option<T>`、`OptionalText` 和 `Result<T>` 显示为 `Some(0)`、`None`、`Ok(42)` 或 `Err(-7, "读取失败")`。展开变量可查看它的字段。

VM 暂停时，可以在 VS Code 的变量面板用 **Set Value** 修改整数、实数和布尔值，包括数组元素、对象字段和可写引用。继续运行时会使用修改后的值。

`yc debug-native --project . --breakpoint src/main.y:10` 以调试信息构建原生程序并启动 GDB。加 `--batch` 会运行到断点并打印调用栈。可以用 `--debugger` 或 `Y_GDB` 指定 GDB；原生编译器须生成 GDB 能读取的调试信息，例如 Linux GCC 生成的 DWARF。

使用 `--backend lldb` 可从同一命令启动 LLDB，路径可由 `--debugger` 或 `Y_LLDB` 指定。LLDB 带 Python 时，省略断点的批处理会把被调试程序的退出状态传回命令行。

如果 GDB 或 LLDB 带有 Python 3.11 或更新版本，可加 `--y-frames` 启用 `y-backtrace`、`y-locals` 和 `y-print VARIABLE`。这些命令使用 Y 的调试信息显示函数调用栈、局部变量和字段。批处理停在源码断点时会一并打印 Y 栈和局部变量。

用 `--breakpoint "main.y:10 if score >= 3.5 && index < 4"` 可在 GDB 或 LLDB 中按 Y 表达式判断是否暂停。条件可读取暂停处的标量、数组元素和对象字段。

VS Code 的 **Y Native (LLDB)** 启动配置会先编译 Y 源码，再用 `lldb-dap` 启动原生程序。可在 `launch.json` 的 `debugger` 字段中指定 `lldb-dap` 路径。

Windows 上还可从命令面板选择 **Y: Debug Native with Visual Studio**。它会用当前项目环境和构建配置生成带 PDB 的原生程序，并用 VS Code 的 C/C++ 扩展启动调试。

Windows 终端可用 `yc debug-native --backend cdb --project . --breakpoint src/main.y:10` 调试 MSVC 生成的程序。可以用 `--debugger` 或 `Y_CDB` 指定 Windows SDK 的 `cdb.exe`。断点从 PDB 解析，也可指向被包含的 Y 源文件。加 `--batch` 会在断点处打印调用栈。

在 [GitHub Releases](https://github.com/youshengithub/y_compiler/releases) 下载 `y-language-tools-*.vsix`，通过 VS Code 的 **Install from VSIX** 安装。扩展默认从 PATH 查找 `yc`，因此还需要安装同一 Release 中的编译器。扩展源码在 [editors/vscode](editors/vscode)，可用 `python editors/vscode/package_vsix.py` 自行打包。命令面板可运行项目测试、检查原生工具链和查看库依赖。

可用命令面板的 **Y: Select Project Environment** 切换项目环境。扩展会用选中的环境做补全、编译诊断、调试和运行项目命令，环境切换时会重启语言服务。可用 `y.compiler.useProjectEnvironment` 关闭自动选择。设置 `y.compiler.buildProfile` 可让诊断、调试和项目测试使用同一个构建配置。

使用支持运行观察的编译器和扩展时，在 VM 或 Windows Y Native 调试会话中运行命令面板的 **Y: Open Runtime Inspector**。暂停后可按线程和调用帧查看变量，点槽位范围分页查看原始值。VM 可以对比同一次函数调用的前后变化、查看线程等待关系，并按需记录运行时间线。Windows 原生视图在后端能解析时会显示进程地址。两种模式都可以修改允许直接写入的数值局部变量。见 [双线程试用与时间线说明](docs/RUNTIME_INSPECTOR.md)。

源码注释在处理预处理指令前移除。注释中的指令不执行，字符串中的 `//` 和 `/* ... */` 保留为文本。删除注释也会保留行列位置。
活动条件分支里的 `#error 消息` 会停止编译，并指出所在文件、行与列。

语法错误会尽量显示原始文件的行号和列号，包括嵌套包含文件中可准确定位的代码行。
宏展开等转换改变列位置时，诊断仍保留源文件和行号。无法定位列时，JSON 中的列为 `null`，文本仍显示预处理后的语法上下文。

宏替换保留字符串和字符字面量。函数式宏支持嵌套调用，也会报告自递归展开错误。
`#if` 和 `#elif` 接受整数表达式、宏和 `defined(NAME)`。`&&` 和 `||` 短路求值，按顺序选择第一个满足条件的分支。
条件编译只处理当前启用分支中的 `#include`。头文件中的宏定义从包含位置开始生效。

`const int WIDTH = 2 * (3 + 1);` 在声明处求值，可直接用于 `int cells[WIDTH]` 和 `case WIDTH`。整数和布尔常量可以引用此前声明的常量及宏。`enum Band { Low = WIDTH, Mid, High = Mid * 2 };` 支持为枚举成员写表达式，省略初值的成员取前一个成员的值加一。
未闭合的块注释和不匹配的条件指令会显示所在的源文件、行号和列号。

通过 `--from-ir` 执行或编译 IR 时，语法错误会显示文件和出错位置。行号、列号从 1 开始，按输入文本计数。在 VM 中运行 Y 源码或带调试信息的 IR 时，如果能定位到出错语句，运行时错误会显示源文件和行号。使用 `--backtrace-on-error` 可查看调用栈。运行时错误中的 IR 指令编号从 0 开始。

保存 IR 或原生程序时，编译器先在输出目录内写入完整文件，再替换目标。写入或替换失败时，原有文件保留。使用 `--from-ir` 导出 IR 时，语法检查通过后才保存。

`IntVector.set()`、`insert()` 和 `remove_at()` 修改现有元素或索引位置。
成功返回 1，索引无效或插入时容量已满返回 0。删除时通过输出数组返回被移除的值。

编译器检查普通函数和方法的参数数量，并允许在定义之前调用。末尾的标量参数可写默认值，例如 `int scale(int value, int factor=2)`。调用方省略 `factor` 时，函数在自己的作用域内计算默认表达式，可以引用前面的参数。方法还可以引用 `this`。

`parse_int(text, count, result)` 解析完整的有符号十进制字段。成功返回 1 并写入结果，
空字段、非数字或超出 64 位范围时返回 0，保留结果原值。

在条件中，`&&` 的优先级高于 `||`，两者都从左至右短路求值。可加括号显式调整组合顺序。`!(条件)` 对条件结果取反，保持内部的短路顺序。
整数表达式也可以直接用作条件，零为假，非零为真。`while(1)` 可搭配 `break` 使用。

比较和逻辑条件可直接用于返回值、赋值、初始化和函数参数。作为值时，条件结果为整数 `0` 或 `1`，逻辑运算保持原有短路顺序。

IR 是逐行文本。空行和 `//` 注释不占指令位置。需要提供预先解析好标签的 IR，跳转偏移相对当前指令。Python VM 和原生后端共享 IR 解析规则，使用有符号 64 位整数和 100,000 个可寻址内存单元。两个运行时都检查整数溢出、除零、非法跳转、越界访问及 Unicode I/O 错误。运行时诊断中的指令位置从 0 开始。

当程序的跳转目标都能静态确定时，原生后端直接生成分支并省去动态分派表。对调用和地址可静态验证的 Y 源码，原生发布构建会移除不可达指令，并同步调整跳转目标和源码位置。可达路径使用内联汇编、显式寄存器或原始指针时，后端保留原有指令编号。IR 常量折叠保留所有分支入口及原有的溢出检查。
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

固定维度的数组也可按引用传递。例如 `void scale(ref real values[3])` 接收三个浮点数，调用时写 `scale(&samples)` 或 `scale(&matrix[row])`。编译器检查元素类型和各维长度，函数内可以用 `len(values)`、`for(ref value in values)`，运行时会检查动态下标。

原生构建可给出 `--cache-dir output/runtime-cache` 或环境变量 `Y_CACHE_DIR`。
普通 Y 源码构建按展开后的文本和编译器实现缓存 IR，位置相关的调试构建生成当前输入的调试资料。
GCC 或 Clang 另缓存目标文件，按工具链、目标、优化参数、环境与预处理后的 C 代码区分。
同一缓存键的并发缺失由文件锁协调。缓存不可用或等待超时时可以继续独立构建。

`--cc-timeout SECONDS` 限制单次 C 工具链调用。超时会结束构建并保留已有输出。Linux 主机也会终止该次工具链调用所属的进程组。`--cache-dir` 可复用 GCC/Clang 的编译目标，以及 MSVC 发布构建所用的运行库目标。缓存目录适合由当前用户或可信构建进程管理，清空后可重新生成。Zig 使用自身的构建缓存。

Windows 从普通终端启动 MSVC 时，同一个缓存目录也会短暂保存工具链探测结果。终端环境或已跟踪的 Visual Studio、SDK 路径发生变化后，会重新探测。
`--windows-gui` 为 Windows 程序选择 GUI 子系统，启动时不打开控制台窗口。`--gui-backend win32` 为使用 `gui.y` 的 Windows 程序启用系统控件，`--gui-backend tk` 使用 Tcl/Tk。
`-Os` 优先减小程序体积，并精简链接后的符号表。与 `--native-debug` 一起使用时保留调试符号。

应用可在文件作用域用 `extern int scale(int value, int factor);` 声明原生函数。构建时用 `--native-source bridge.c` 链接 C 适配文件，用 `--native-lib NAME` 链接它需要的库。这里的 C 函数签名为 `int64_t y_ext_scale(const int64_t *args, int64_t count)`。编译器会检查 Y 调用的参数数量，参数与返回值使用有符号 64 位整数。VM 执行到原生调用时会给出诊断。手写 IR 可使用 `NCALL scale 2`。

使用 `extern c` 或 `extern cpp` 可以声明库中已有的普通函数，编译器会按声明生成调用代码。例如，调用 C 标准库的 `abs`，或者用 `as` 把有命名空间的 C++ 函数绑定到一个 Y 名字。

```y
extern c i32 abs(i32 value);
extern cpp i32 score(i32 value) as metrics::score;
outnum(abs(-7));
out(32);
outnum(score(4));
```

如果 `metrics::score` 的实现位于 `metrics.a`，可用 `yc example.y --target native --cc zig --native-lib ./metrics.a`。也可以用 `--native-lib NAME` 按名称链接，或用 `--native-source CODE.cpp` 一起编译库源码。C++ 库和 Y 原生构建需要使用兼容的目标 ABI 和工具链。

Linux 程序可用 `--native-rpath '$ORIGIN/lib'` 从可执行文件旁的 `lib/` 加载带 SONAME 的动态库。也可在项目的 `[native]` 中写 `rpaths = ["$ORIGIN/lib"]`，并把 `project.output` 指向交付目录中的可执行文件。

### 交付原生应用

将应用需要携带的私有共享库声明在项目或库清单中。例如 Windows 上链接 SQLite 的项目可以写成下面这样。

```toml
[native]
libraries = ["vendor/sqlite3.lib"]
runtime_libraries = ["vendor/sqlite3.dll"]
```

运行 `yc build` 会输出完整应用目录的路径。Windows 把 DLL 放在程序旁，Linux 把共享库放在 `lib/` 并使用相对加载路径。目录内的 `application.json` 记录程序名称和文件校验值。可用 `yc build -o dist` 选择存放这些应用目录的位置。

`[project].name` 指定程序名。`yc init` 默认使用项目目录名，也可用 `--name` 指定。在 `[assets]` 中将应用目录内的文件名映射到项目里的源文件，例如 `"share/defaults.txt" = "data/defaults.txt"`。构建工具将声明的文件随程序发布并记录校验值。

一个库包可以按目标平台提供不同的链接输入。通用设置放在 `[native]`，目标设置放在 `[native.targets.x86_64-windows]`、`[native.targets.x86_64-linux]` 或 `[native.targets.aarch64-linux]`。例如，同一 SQLite 模块可以在 Windows 携带 DLL，在 Linux 使用由 `pkg-config` 提供的 `sqlite3` 系统库。应用使用同一个 `import` 和依赖锁。`yc build` 会将选中的系统包要求记录在 `application.json` 中。

原生包也可以声明适用的 ABI，例如 `[native.targets.x86_64-windows-msvc]`、`[native.targets.x86_64-windows-gnu]`、`[native.targets.x86_64-linux-gnu]` 或 `[native.targets.x86_64-linux-musl]`。选中的 ABI 表可覆盖对应平台表中的具体字段。只有专用产物的库会在构建前报告缺少的 ABI。`yc doctor` 和 `yc build` 报告已选分支。用 Zig 构建时可用 `--linux-libc` 选择 Linux 的系统库。

原生编译会在能验证局部标量、当前帧与直接调用关系时，让 C 编译器处理局部变量和函数调用。当前支持无递归的直接调用，原生调试和其余程序沿用通用 IR 路径。

如果同一个 C++ 名称有多个重载，分别给它们写 Y 声明即可。例如 `extern cpp i32 score32(i32 value) as vendor::metrics::score;` 和 `extern cpp u64 score64(u64 value) as vendor::metrics::score;`。

也可直接使用命名空间名称。例如声明 `extern cpp i32 vendor::metrics::score(i32 value);` 后，调用 `vendor::metrics::score(value=5)`。同名声明可按 Y 参数类型选择重载。若两个原生签名在 Y 中有相同的参数类型，可用 `as` 给它们分别起名。

原生 `bool` 返回值和具名记录中的 `bool` 字段在 Y 中保持布尔类型。`auto flag = native_check();` 得到布尔值，`!flag` 执行逻辑取反。

`bool` 数组可以传给 `array_in_bool`、`array_inout_bool` 和 `std_vector_ref_bool` 等绑定。`std_array_bool_2` 返回包含两个 `bool` 的 Y 定长数组。已有的整数数组也能用于布尔缓冲区，原生调用前仍会检查读入的元素是否为 `0` 或 `1`。

可在 C++ 名称里写显式模板实参，例如 `demo::shift<-7>` 或 `std::array<int32_t,3>`。类型实参可用限定名和嵌套模板，非类型实参可写整数字面量或限定名。

可声明的值类型为 `i8`、`u8`、`i16`、`u16`、`i32`、`u32`、`i64`、`u64`、`bool`、`char`、`ptr`、`f32` 和 `f64`，返回类型还可以用 `void`。声明应和库的实际签名一致。例如，本项目的 Windows 和 Linux x86-64 目标都用 `i32` 声明 C 的 `int`，Y 侧仍用 64 位整数传入。`ptr` 对应 `void *`。`void` 调用结束后结果槽为 0。

`long`、`ulong`、`size_t`、`ptrdiff_t`、`intptr_t` 和 `uintptr_t` 使用原生平台的类型。其中 `ulong` 对应 `unsigned long`。同一条 `extern c long labs(long value);` 声明可以在 Linux 和 Windows 上使用，参数按目标平台的 `long` 范围检查。64 位无符号值保留全部位，最高位为 1 时在 Y 的整数单元中显示为负数。

`short`、`ushort`、`c_int` 和 `c_uint` 分别对应原生的 `short`、`unsigned short`、`int` 和 `unsigned int`。`wchar_t` 和 `wint_t` 传递单个原生宽字符值，可以用于 C++ 重载。它们的输入范围也由目标工具链决定。

`llong` 和 `ullong` 对应 `long long` 和 `unsigned long long`，可以与 `long`、`ulong` 分别选择不同的重载。C++ 模板符号和类型可以直接写 `std::pair<long long, unsigned long long>` 等多词参数。

在 Y 文件中可以用 `#include c <stdlib.h>` 或 `#include cpp <string>` 把头文件交给原生编译器。引号路径相对于写这条指令的 Y 文件解析，例如 `#include cpp "vendor/metrics.hpp"`。工具链的头文件搜索目录可用 `--native-include-dir` 添加。命令行也可以用 `--native-c-header` 或 `--native-cpp-header` 补充头文件。仍用 `extern c` 和 `extern cpp` 声明要在 Y 中调用的函数。C 编译器校验函数指针类型，C++ 编译器据此选择重载和可由签名推导的模板实例。

可用 `yc bind-header` 从头文件生成选定函数的 Y 声明，再把生成文件包含进项目。系统头文件写成带引号的尖括号形式。本地头文件用路径，可重复传 `--symbol`，C++ 函数名可以带命名空间。生成的函数名默认以 `ffi_` 开头，重载依次加上编号。

```sh
yc bind-header '<math.h>' --symbol fabs -o math_bindings.y
yc bind-header vendor/metrics.hpp --symbol metrics::score --prefix metrics -o metrics_bindings.y
```

在多个版本中重用同一套生成参数时，可以写进 `yproject.toml`。配方中的头文件和输出路径相对于清单目录。

```toml
[bindings.metrics]
header = "vendor/metrics.hpp"
symbols = ["metrics::score"]
prefix = "metrics"
output = "lib/metrics_bindings.y"
```

在项目里执行 `yc bind-header --binding metrics`。也可用 `--project` 从其他目录指定清单。命令行可覆盖输出路径、前缀等参数。打包 Y 库时，清单指定的本地头文件和生成结果进入 `.ylib`。头文件引用的其他源码仍可通过 `[native].include_dirs` 一起打包。

用 `--all` 可一次导入本地头文件中声明的非模板自由函数。`--namespace metrics` 可限定 C++ 命名空间，`--skip-unsupported` 会列出跳过的接口。可用 `--symbol api::Counter::Counter`、`--symbol api::Counter::read` 和 `--symbol 'api::Counter::~Counter'` 选取公有构造函数、方法和析构函数。生成的绑定保留方法的 `const` 和引用限定，调用者用生成的析构绑定释放由构造绑定返回的对象。

用 `--enum api::Mode` 可以把枚举成员导入为 Y 整数常量，并与同一头文件的函数绑定一起使用。

用 `--constant SQLITE_OPEN_READONLY` 生成头文件中的整数宏，C++ 常量可指定限定名，例如 `--constant api::Flags::enabled`。绑定清单可写 `constants = ["SQLITE_OPEN_READONLY"]`。常量沿用 `--prefix`，用选定的 Clang 目标、宏和头文件计算，可直接用于 Y 的数组长度、`case` 及虚拟机。整数、布尔值和整数枚举的位宽最多为 64 位。

原生构建会用本次编译的头文件和设置核对生成的整数常量。更换目标、头文件或宏之后，如果值发生变化，编译器会提示重新生成绑定。

`--constant` 也接受 UTF-8 字符串字面量和由它直接初始化的常量字符数组。生成的 `text` 保留原有的 UTF-8 字节和内嵌零字节，省略 C 字符串的结尾零字节。C++ 在编译时核对数组内容。C 在编译时核对类型和大小，并在执行 `main()` 前核对字节。输入为宽字符、无效 UTF-8 或额外填充的数组时，生成器会指出原因。

用 `--symbol "api::adjust<double,2>"` 可为明确指定的 C++ 模板实例生成绑定。Clang 会检查该实例是否存在，以及模板实参能否唯一选出一个函数或公开方法。

如果只想导入某个重载，用 `--overload "api::adjust=double(double)"` 指定返回类型和参数类型。成员函数可用完整的成员函数指针类型，例如 `--overload "api::Meter::read=double(api::Meter::*)(double) const &"`。

用 `--cpp-standard 20` 导入 `std::span` 参数或返回值时，生成的声明会保留元素的只读属性和固定长度。动态长度返回值可复制到 Y 提供的输出数组。

如果 C 接口规定某个 `const char*` 或 `const wchar_t*` 指向以零结尾的字符串，用 `--c-string 函数名:参数序号` 标注，序号从 1 开始。可用 `--c-string 函数名:return` 标注返回值，把文本复制到 Y 调用时提供的数组。

可用 `--text-output 函数名` 为 C 字符串和 C++ 字符串结果生成自动取容量的绑定。调用时把一维可写数组或切片放在最后，例如 `auto written = ffi_echo("你好", text);`。手写声明时可把返回类型写成 `auto_cstr` 或 `auto_std_string` 等对应的类型。调用返回写入的码点数，容量不足时返回 `-2` 并保留原内容。按照返回长度使用结果，例如 `if(written >= 0) { print_str(text, written); }`。

用 `--pointer-arg frexp:2=out` 可将 C 的 `int *` 输出参数导入为可写的 Y 存储。声明并传入 `int exponent=0;` 和 `&exponent`，调用结束后读取该变量。模式 `inout` 读取旧值并写回，`in` 适用于只读的 `const T *` 参数。

原生接口在指针后紧接元素个数时，可以用 `--buffer-arg 函数名:参数序号=模式` 将两者一起绑定到一个 Y 数组。例如，对 zlib 使用 `yc bind-header '<zlib.h>' --symbol crc32 --buffer-arg crc32:2=in --package zlib -o zlib.y`，随后可用 `ffi_crc32(0, data)` 计算字节数组的校验值。适配层会检查元素和长度能否转换到声明中的 C 类型。

使用变参函数时，可以用 `--variadic printf=i32,real` 给出每次调用使用的额外参数类型，再用 `--c-string printf:1` 声明格式字符串。生成的绑定检查指定参数并应用 C 的默认参数提升规则。

生成声明时需要 LLVM 的 libclang，可用 `--libclang` 或 `Y_LIBCLANG` 指定。当前可生成使用标量、原生指针、普通值记录和 C++ 对象引用的函数绑定，包括带定长数组的嵌套 C 结构、C 枚举和 C++ `enum class`。模板和需要指定缓冲区语义的接口也可以手写 `extern`。生成的 Y 声明由常规原生工具链编译。

有名称的整数和布尔位字段也可导入。`unsigned int priority : 3` 会生成 `bit_c_uint_3 priority`，在 Y 记录里占一个整数单元。传回 C/C++ 前会核对位字段的取值范围。

函数签名使用 `std::array`、`std::vector` 或 `std::deque` 时，可以生成对应的 Y 数组绑定。`std::vector` 和 `std::deque` 的返回值通过调用时提供的 Y 输出数组接收，自定义分配器需要手写适配。

导入使用函数指针、`std::function` 或其常量引用作为参数的接口时，可同时生成 Y 回调声明。支持标量和原生指针作为回调参数和返回值，可传入 `&handler` 或签名匹配的 `auto` 函数值。

直接将 `&handler` 传给声明了签名的 C/C++ 回调参数时，Y 可根据回调的参数和返回类型选择泛型实例。例如 `double(double)` 回调可以直接接收 `T twice<T:numeric>(T value)` 的地址。

标准 C++ 字符串和按值使用的字符串视图可接收 Y 的字符串字面量或字符数组。字符串结果写入调用时提供的字符数组，并返回写入长度。

导入支持的 `std::optional`、`std::pair`、`std::tuple`、`std::variant` 和 `std::expected` 时，会为结果的字段生成 Y 值类型。使用默认删除器的 `std::unique_ptr` 和 `std::shared_ptr` 返回值也会生成释放绑定。把 `&handle` 传给按值接收 `unique_ptr` 的绑定会转移所有权，并清空原句柄。

对于使用具名自定义删除器、`get()` 返回普通指针的 `std::unique_ptr<T,D>`，Y 会保留原生所有者和删除器状态。生成的借用函数返回 `T*`，释放函数由原删除器清理资源。传给引用参数时使用所有者句柄，按值转移时传入 `&handle`。

解析需要 Clang 内置头文件时，`yc doctor` 可显示检测到的资源目录。单独安装 libclang 时，可通过 `--resource-dir` 或 `Y_CLANG_RESOURCE_DIR` 指定同版本的 Clang 资源目录，其中应包含 `include/stddef.h`。

交叉编译时可用 `yc bind-header --target aarch64-linux-gnu --sysroot /path/to/sysroot ...`，让 Clang 按目标平台读取宏、类型和系统头文件。原生构建时选择对应的编译目标和工具链。

头文件依赖宏时，可用 `yc bind-header -D FEATURE=1 ...` 读取声明，并在原生构建时加 `--native-define FEATURE=1`。项目也可用 `[native].defines` 保存这些设置。同名命令行宏覆盖项目宏。

`yc bind-header --project . --build-profile debug ...` 会沿用该配置的原生包含目录、宏、C++ 标准和 pkg-config 包。命令行仍可覆盖宏和 C++ 标准。

已有 C 或 C++ 项目时，可以用 `yc bind-header api.h --compile-db build --compile-unit src/api.cpp --symbol api::read -o api.y` 从 `compile_commands.json` 读取头文件搜索路径、宏、语言标准和显式目标。只含一条编译命令时可省略 `--compile-unit`。结合 Y 原生构建使用时，仍由 `[native]` 或构建参数提供编译和链接设置。

使用系统库时，可在 `[native].packages` 填入 pkg-config 包名和可选的版本约束，例如 `packages = ["zlib >= 1.2"]`，或构建时传 `--package "zlib >= 1.2"`。本地 Y 库声明的包也会传给使用者的原生构建。`yc bind-header` 接受同样的 `--package` 来查找头文件。交叉编译时可用 `--pkg-config` 指定目标的工具，或用 `PKG_CONFIG_LIBDIR` 指定目标的包配置目录。MSVC 需要支持 `--msvc-syntax` 的 pkgconf。`--pkg-config-static` 会附加包声明的静态链接依赖。

原生类型或重载不匹配时，工具链的诊断会指向对应的 Y 绑定声明，包括被包含的 Y 文件。用 `--debug-symbols` 导出的 IR 会保留这些位置。

原生构建和 `--check-native` 支持 `--cpp-standard 20` 和 `--cpp-standard 23`。这个选项同时用于生成的调用代码和 `--native-source` 提供的 C++ 文件。

`extern c` 和 `extern cpp` 支持用 `real` 声明 C/C++ 的 `double` 参数和返回值。`real32` 对应 C/C++ 按值传递的 `float`，在调用边界转换，Y 代码中仍是 `real`。`f32` 和 `f64` 也分别对应 `float` 和 `double`，Y 侧用整数保存位模式。可用 `f32bits(1.25)` 或 `f64bits(-2.0)` 生成位模式。

用 `out_real` 或 `inout_real` 把 `&value` 传给 C 的 `double *` 参数，`in_real` 对应 `const double *`。C++ 的 `double &` 和 `const double &` 参数可用 `ref_real` 和 `constref_real`。这两种 C++ 引用返回类型会把返回的浮点值复制到 Y 的结果中。

`in_real` 和 `constref_real` 可以直接接收已有变量、只读引用或只读切片元素。也可以写 `&value`。

`#include <float64.y>` 提供 `f64_add`、`f64_sub`、`f64_mul`、`f64_div`、`f64_negate`、`f64_equal`、`f64_less` 和 `print_f64`。这些函数直接接受 `f64bits(1.25)` 或原生 `f64` 调用返回的位模式，可在 VM 和原生程序中使用。`f64_from_int` 将整数转成浮点位模式，`f64_to_int` 向零截断并检查整数范围。

以下 Windows 示例直接调用 C 标准数学库的 `fabs` 和 C++ 的 `std::pow`。

```y
#include c <math.h>
#include cpp <cmath>
extern c real absolute(real value) as fabs;
extern cpp real power(real base, real exponent) as std::pow;
outnum(power(absolute(-2.0), 3) + 0.5);
```

```powershell
yc math.y --target native --cc zig -o math.exe
```

可以用同一个头文件声明并调用 C++ 类的公开成员。用 `as new Class` 构造对象，`as method Class::method` 或 `as const_method Class::method` 绑定成员函数，`as delete Class` 释放对象。成员调用的第一个 Y 参数是同类型对象的 `ptr`。用 `defer` 可在作用域结束时释放它。

如果成员函数声明了引用限定符，在成员名后写 `&` 或 `&&`，例如 `as const_method Box::view &`。调用 `&&` 重载时，C++ 将对象视为右值，Y 仍按原来的方式管理对象生命周期。

工厂函数返回 `std::unique_ptr<Meter>` 时，可以先声明 `extern pointer MeterPtr as Meter;`，再用 `extern cpp unique_ptr_MeterPtr make();` 绑定。返回值将对象所有权交给 Y。拿到指针后可用 `defer release(value);` 配合 `as delete Meter` 释放对象。空结果返回 `0`，绑定支持使用默认删除器的 `unique_ptr`。

C++ 以值接收 `std::unique_ptr<Meter>` 时，用 `take_unique_ptr_MeterPtr` 声明参数并传入 `&handle`。进入原生函数前，Y 将对象所有权移交给 C++，并把 `handle` 清零。同一次调用会拒绝重复移交同一个非空指针，或让移交位置与其他引用重叠。

原生函数需要借用已有对象时，以 `MeterPtr` 为例，`object_ref_MeterPtr` 对应 `Meter &`，`object_constref_MeterPtr` 对应 `const Meter &`，`object_rref_MeterPtr` 对应 `Meter &&`。Y 直接传入指针值。前两种引用也能作为返回类型，返回的是原对象的地址，使用期间要保持原对象有效。

工厂返回 `std::shared_ptr<Meter>` 时用 `shared_ptr_MeterPtr`。每次返回创建一个独立的 Y 句柄，共享 C++ 的引用计数。值参数使用同一个类型名，`shared_ptr_ref_MeterPtr` 和 `shared_ptr_mut_MeterPtr` 分别传只读引用与可写引用。可声明 `extern pointer MeterOwner as std::shared_ptr<Meter>;`，并用 `as delete std::shared_ptr<Meter>` 释放句柄。直接复制 Y 整数只复制句柄地址，需要独立所有权时可调用以值接收并返回 `shared_ptr_MeterPtr` 的绑定。

运算符重载也能绑定到普通的 Y 函数名。比如用 `as const_method Box::operator[]` 读取元素，用 `as const_method Box::operator()` 调用函数对象，用 `as demo::operator+` 选择头文件中的非成员重载。参数、返回类型和引用限定符决定具体使用哪个重载。

用 `extern cpp bool ready(BoxPtr value) as const_convert Box &;` 可绑定 `operator bool() const &`。`convert` 用于可写接收者，和 `const_convert` 一样按声明返回类型选定转换运算符。

C++ 异常会报告原生函数名。继承 `std::exception` 的异常会附带 `what()` 的内容。使用 `--native-debug` 会同时报告相应 Y 绑定的源文件和行号。

可以绑定头文件声明的全局变量或 C++ 静态成员。`extern c i32 read_count() as get count;` 读取 `count`，`extern cpp void set_level(i32 value) as set Config::level;` 更新 `Config::level`。工具链会核对实际类型和可写性。变量可使用标量、指针和已声明的值记录。

实例字段使用 `as get_field Type::member` 或 `as set_field Type::member`，第一个参数是对象指针。读取支持 `const` 字段和指向 `const` 对象的指针。设置要求字段可写。编译器通过 C++ 成员指针绑定公开的、可取地址的字段。

`std_string` 和 `std_wstring` 也可读写 C++ 字符串字段或全局变量。读取会把文本复制到 Y 提供的数组，写入会更新原生对象持有的字符串。把设置函数的参数声明为 `auto_std_string` 或 `auto_std_wstring`，就能直接传入 Y 的文本字面量。`std_string_view` 和 `std_wstring_view` 可用于读取已有视图。

`as get` 也可以读取整数宏和枚举常量。例如从 `<stdlib.h>` 读取 `EXIT_SUCCESS`，或绑定 C++ 的 `Device::State::ready`。

```y
extern cpp ptr make_string() as new std::string;
extern cpp void push_character(ptr self,char value) as method std::string::push_back;
extern cpp u64 count_bytes(ptr self) as const_method std::string::size;
extern cpp void destroy_string(ptr self) as delete std::string;
```

`std::string::size` 返回字节数。完整的 [C++ 字符串示例](examples/native_cpp_string.y) 直接构造、修改、查询和释放字符串。

```powershell
yc examples/native_cpp_string.y --target native --cc zig --native-cpp-header string -o output/cpp-string.exe
```

文本参数接收 Y 数组的首地址和 Unicode 码点数。`cstr` 生成以零结尾的 UTF-8，`utf8` 传递 UTF-8 指针和字节长度。C++ 绑定还可声明 `std_string`、`std_string_ref` 和 `std_string_view`，分别匹配 `std::string`、`const std::string &` 和 `std::string_view`。

`auto_cstr`、`auto_utf8` 和 `auto_std_string_view` 也接受 `text` 值，绑定直接借用已有的 UTF-8 字节。`auto_cstr` 会拒绝内嵌零字节。带长度的接口按原长度传递。绑定会把 `text` 转为 C++ 对象时，`std::string` 按自己的值语义创建内容。

`std_string_view_ref` 匹配 `const std::string_view &`。宽字符和固定编码的视图也可使用 `_view_ref`，头文件绑定会自动选择参数和返回值的类型。

`auto_std_string_mut` 匹配 `std::string &`。传入一个可写的一维整数数组，调用读取第一个零之前的码点，返回时将修改后的字符串和结尾零写回。同一类型的两个参数指向同一个数组时共享修改。更新后的字符超出容量或编码无效时，Y 报错并保留原缓冲区。宽字符和固定编码的字符串也支持 `_mut`。

将文本参数声明为 `auto_cstr`、`auto_wcstr` 或 `auto_std_string_ref` 等类型，调用时只传字符串字面量或一维固定长度整数数组。运行时从数组开头读到第一个零值或数组末尾。需要把内嵌零也传给原生函数时，可使用 `utf8`、`wide_span` 等类型并显式传入长度。

返回文本的绑定在 Y 调用末尾追加输出首地址和容量。返回值是写入的码点数，短缓冲区会返回 `-2` 并保留旧内容。[Unicode 示例](examples/native_cpp_unicode.y) 直接调用 C 的 `strlen` 和 C++ 的 `std::string`，并把中文和 emoji 读回 Y。

```powershell
yc examples/native_cpp_unicode.y --target native --cc zig --native-c-header string.h --native-cpp-header string -o output/cpp-unicode.exe
```

`wcstr` 传递以零结尾的 `const wchar_t *`。`wide_span` 传入宽字符指针和原生单元数，保留内嵌的零。C++ 可用 `std_wstring`、`std_wstring_ref` 或 `std_wstring_view`。Y 仍按 Unicode 码点计数，宽字符长度由宿主决定。例如 emoji 在 Windows 的 UTF-16 中占两个单元，读回 Y 后占一个。

需要固定编码时，可以使用 `std_u8string`、`std_u16string`、`std_u32string` 和对应的 `_ref`、`_view` 形式。它们分别使用 UTF-8、UTF-16、UTF-32，在 Linux 和 Windows 上行为一致。`std_u8string` 使用 C++20，编译器会自动选择。Y 侧仍以码点读写，原生回传的非法编码或空间不足会返回错误，保留原输出数组。

接收单个编码单元的原生函数可用 `char16_t`、`char32_t`，C++20 还支持 `char8_t`。Y 侧使用整数，为参数检查相应类型的位宽。C++ 重载会区分这些字符类型。

```powershell
yc examples/native_cpp_wide.y --target native --cc cl -o output/cpp-wide.exe
```

`extern record` 按顺序声明 Y 数组中的字段，并用 `as` 指定头文件里的原生类型。以值接收原生结构体的函数在 Y 侧接收一个数组首地址。返回结构体的函数在 Y 参数末尾接收一个输出数组首地址，并返回写入的字段数量。宿主编译器处理结构体布局、对齐和平台传参规则。

```y
extern record quotient(i32 quot,i32 rem) as div_t;
extern c quotient divide(i32 numerator,i32 denominator) as div;
int parts[2];
divide(17,5,&parts[0]);
```

```powershell
yc examples/native_c_div.y --target native --cc cl --native-c-header stdlib.h -o output/c-div.exe
```

C 标签类型可以用 `as struct Point`，C++ 类型用限定名，例如 `as math::Point`。字段支持标量、原生指针、已声明的记录和固定长度数组。嵌套记录按字段声明顺序展开，数组按下标展开，每个标量或指针占一个 Y 单元。编译器会用原生头文件核对字段类型和数组长度。C++ 记录使用可平凡复制的聚合类型。

C++ 聚合的 `std::array` 字段可声明为 `std_array_real32_4 samples`。它在 Y 侧是有四个 `real` 元素的数组，在 C++ 侧保持 `std::array<float, 4>`。元素也可以是已声明的记录。

写 `extern record value Point(i32 id, real x) as struct Point;` 可以同时声明 Y 类型。原生绑定若声明返回 `Point`，调用侧可直接写 `auto p = make_point(3);` 或 `make_point(3).x`。按值参数可直接传入 `p`，`inout_Point` 和 `ref_Point` 参数传入 `&p`。`real32` 字段在原生结构中对应 `float`，在 Y 中读写 `real`。普通的 `extern record` 仍可用于显式传地址的绑定。

`in_Point` 和 `constref_Point` 也可以直接接收 `p`、只读切片的元素或 `make_point(3)` 的返回值。原生函数通过只读指针或只读引用接收这个值。

`extern optional MaybeScore(real);` 把 C++ 的 `std::optional<double>` 映射成一个 Y 值类型。调用方用 `result.present` 检查是否有值，再读 `result.value`。空值返回或写回时，`present` 为 `false`，`value` 清零。也可以用 `extern optional MaybePoint(Point);` 包装已经声明的 C++ 值记录。

可选值、元组、`pair`、`variant` 和 `expected` 的字段也可以使用已声明的原生指针类型。例如 `std::optional<const Entry*>` 的 `present` 能区分空可选值和一个值为零的原生指针。

`extern tuple Summary(i32 count, real score);` 对应 `std::tuple<int32_t, double>`，Y 侧用 `result.count` 和 `result.score` 访问元素。`extern record value Summary(i32 count, real score) as std::pair<int32_t,double>;` 可以按同样方式绑定 `std::pair`。字段与原生元素按声明顺序对应，可以嵌套值记录、元组和可选值。

`extern variant Reading(i32 count, real score);` 对应 `std::variant<int32_t, double>`。`result.index` 为 `0` 时使用 `result.count`，为 `1` 时使用 `result.score`。传入 C++ 时只读取和校验当前分支。返回或写回时，未选中的字段清零。C++ 的无值状态返回 `index = -1`，传入 C++ 前应选定一个有效分支。

空分支用 `monostate` 表示。例如 `extern variant Reading(monostate empty, real score);` 对应 `std::variant<std::monostate, double>`。当 `index` 为 `0` 时，`empty` 的 Y 值是 `0`。

`extern expected Reading(i32 value, i32 error);` 对应 C++23 的 `std::expected<int32_t, int32_t>`。`result.present` 为真时读取 `result.value`，否则读取 `result.error`。写回时另一字段清零。成功分支没有值时，用 `extern expected Status(void done, i32 error);`。使用这种绑定时，编译器会自动采用 C++23。

用 `yc bind-header api.hpp --cpp-standard 23 --export vendor::read=read -o binding.y` 可以生成公开的 Y 函数。对于支持的 `std::expected<T, E>`，整数或枚举错误码进入 Y 的 `Result`。应用从绑定模块导入后，可写 `read()?`，并用同一个 `catch` 处理这类失败与 C 状态码绑定返回的失败。

`extern record value Wave(real re, real im) as std::complex<double>;` 将两个字段依次映射到实部和虚部。`std::complex<float>` 用两个 `real32` 字段。可以直接绑定 `std::abs`、`std::conj`，也可以把复数放进元组、可选值或原生容器。

C 头文件里的 `float _Complex`、`double _Complex` 和 `long double _Complex` 也可以用 `yc bind-header` 自动绑定。Y 通过 `re` 和 `im` 访问两个分量，支持按值传参、返回和嵌套在结构体数组中。原生构建使用支持 C 复数类型的 GCC、Clang 或 Zig 工具链。[C 复数说明](https://gcc.gnu.org/onlinedocs/gcc/Complex.html)

`long_double` 保留 C/C++ 的 `long double` 参数和返回类型，也可用于引用、原生容器、回调和 `std::complex<long double>` 的分量。Y 变量仍是 64 位 `real`，原生接收时按宿主类型扩展，返回时转换回 64 位精度。

`extern record value Millis(i64 ticks) as std::chrono::milliseconds;` 将字段映射到 `count()`。字段类型须与 C++ 的 `rep` 一致。也可绑定 `std::chrono::duration<double,std::ratio<1,100>>` 等自定义单位，原生类型保留其周期，字段始终读取该单位的计数。

`extern record value Stamp(Millis sinceEpoch) as std::chrono::time_point<std::chrono::system_clock,std::chrono::milliseconds>;` 把时间点映射为从其时钟纪元开始的时长。在 Y 中用 `point.sinceEpoch.ticks` 读取计数。时长字段须对应原生时间点的 `duration` 类型。

`extern record value Mask(bool bits[70]) as std::bitset<70>;` 逐位映射 C++ 位集，`bits[0]` 对应 C++ 的下标 `0`。编译器核对数组长度与位集长度。

`yc bind-header` 可自动生成复数、时长、时间点和位集的值绑定，字段分别为 `re` 与 `im`、`ticks`、`sinceEpoch` 和 `bits`。

这类记录也可以是容器元素。例如 `std_vector_ref_Point` 接收 Y 的 `Point` 数组，`std_span_inout_Point` 可以写回数组中的各个字段。返回 `std_array_Point_2` 时，Y 编译器会推导出包含两个 `Point` 对象的定长数组。

```y
extern record point(i32 x,i32 y) as struct Point;
extern record shape(point vertices[3],i32 color) as struct Shape;
```

`shape` 在 Y 数组中占七个单元，依次存三组 `x, y` 和一个 `color`。

`extern pointer` 声明指向指定原生类型的指针，可加 `const`。Y 用一个整数单元保存指针，头文件提供实际的类型，例如 `struct tm *`、`const struct tm *` 或 `demo::Packet *`。指针由原生库分配和释放，生命周期遵循库接口约定。

指针别名也能用于输出参数、引用和数组。比如 `out_PacketPtr` 绑定 `Packet **`，`ref_PacketPtr` 绑定 `Packet *&`，调用时传 `&handle`。`constref_PacketPtr` 对应 `Packet * const &`，可以直接传已有的 `handle`。`std_array_PacketPtr_2` 对应含两个指针的原生定长数组。

```powershell
yc examples/native_c_time.y --target native --cc cl --native-c-header time.h -o output/c-time.exe
```

`extern scalar dword(u32) as DWORD;` 保留头文件里的具名整数类型，同时声明 Y 中使用的位宽和符号。该语法也支持 C 枚举和 C++ 作用域枚举。例如可用 `extern scalar code(u8) as demo::Code;` 绑定 `enum class Code : uint8_t`。

给原生函数传标量或记录的地址时，可以用 `in_i32`、`out_i32` 和 `inout_i32` 分别匹配只读、只写和读写指针。把 `i32` 换成记录或具名整数的别名即可使用该类型。C++ 另支持 `ref_` 和 `constref_`。调用时传 `&变量` 或 `&数组元素`，可写参数在调用正常返回后写回。C++ 返回记录引用时，在 Y 参数末尾追加输出记录地址，返回写入的单元数。

```powershell
yc examples/native_cpp_reference.y --target native --cc cl --native-c-header stdio.h --native-cpp-header utility -o output/cpp-reference.exe
```

[Windows SDK 示例](examples/native_windows_types.y) 直接调用 `GetFileAttributesW`、`GetProcessHandleCount` 和 `GetSystemTimeAsFileTime`，把 `DWORD` 和 `FILETIME` 写回 Y。

```powershell
yc examples/native_windows_types.y --target native --cc cl --native-lib kernel32 -o output/windows-types.exe
```

调用 C 或 C++ 普通变参函数时，可以用 `...` 分隔原生函数的固定参数和这次绑定要传的变参种类。每个 Y 声明的参数数量固定，同一个原生函数可以绑定多个调用形式。C/C++ 工具链会按目标 ABI 执行默认参数提升，例如将 `i8` 提升为 `int`，将 `f32` 提升为 `double`。

```y
extern c i32 print_number(cstr format,...,i8 integer,f32 number) as printf;
```

```powershell
yc examples/native_c_variadic.y --target native --cc cl --native-c-header stdio.h -o output/c-variadic.exe
```

`extern callback` 为 C/C++ 函数指针声明签名，参数和返回支持标量、具名整数和命名指针。调用原生函数时用 `&函数名` 传入匹配的 Y 函数。原生库在这次调用期间从同一个线程触发回调，Y 会建立新的栈帧并执行它。同一线程可以嵌套调用。示例把一个 Y 函数传给 C，由 C 调用两次。

浮点回调可声明为 `extern callback Transform(real32) returns real32;`，匹配 C/C++ 的 `float (*)(float)`。Y 函数写 `real adjust(real value)`，编译器检查参数和返回类型。使用 `real` 声明则匹配 C/C++ 的 `double`。

C++ 接口接收 `std::function` 时，可以把同一个回调别名写成 `std_function_Transform`（值参数）或 `std_function_ref_Transform`（`const &` 参数）。C++ 可复制这个回调，在外层调用仍执行时从当前线程调用，嵌套调用也会分派到各自绑定的 Y 函数。调用返回后或在其他线程调用时，回调会抛出 `std::logic_error`。

```powershell
yc examples/native_c_callback.y --target native --cc cl --native-c-header examples/native_c_callback.h -o output/c-callback.exe
```

`cells_in` 和 `cells_out` 可把 Y 数组的一段借给 C 或 C++。调用时分别传首元素地址和单元个数，原生函数接收一个 64 位整数指针和一个 `size_t`。调用端按数组实际容量填写单元个数。运行时检查整个区间是否落在 Y 内存中。原生函数只能在本次调用期间使用指针，后台任务需要先复制输入。

`span_in_u8`、`span_out_u8` 和 `span_inout_f32` 可传递元素更窄或为浮点型的缓冲区。调用时仍传地址和元素数。原生函数接收实际类型的指针及 `size_t`，可写的元素在调用正常返回后写回。相同类型、地址和长度的参数共享原生缓冲区。部分重叠的缓冲区会在调用前报错。

C++ 的 `std::vector<T>` 可以直接接收 Y 的固定长度数组。`std_vector_i32` 按值传给 C++，`std_vector_ref_i32` 对应 `const std::vector<int32_t> &`，`std_vector_mut_i32` 对应可写引用。可写引用在调用成功且元素数保持原长度时写回。相同类型、地址和长度的引用共享同一个容器。

`std_deque_i32`、`std_deque_ref_i32` 与 `std_deque_mut_i32` 对应 `std::deque<int32_t>` 的按值、常量引用和可写引用绑定，使用相同的数组参数和输出容量规则。

用 `std_vector_real` 可把 Y 的 `real` 数组传给 `std::vector<double>`。返回向量的绑定额外接收一个可写的固定长度数组，返回写入的元素数。容量不足时返回 `-2`，目标数组保留原值。

`std_vector_real32` 用于 `std::vector<float>`，`array_in_real32` 和 `array_inout_real32` 可传给原生的 `float*` 加长度接口。Y 数组仍用 `real` 存储，编译器会逐元素转换。写回时把原生单精度值转换回 `real`。

`ref_real32` 和 `constref_real32` 对应 C++ 的 `float&` 和 `const float&`。Y 侧使用 `real` 变量，适配层按单精度计算并将结果转换回 Y。C++ 的布尔引用可以用 `ref_boolean` 和 `constref_boolean` 绑定 Y 的 `bool`。头文件导入会自动选用这些绑定。

头文件导入也能处理接收指针地址的参数，例如 C 的 `sqlite3 **` 或 C++ 的 `Widget *&`。用 `int handle = 0;` 创建指针存储，再传入 `&handle`。原生函数写入的指针会回到同一个变量，可直接传给该库的后续调用。

`std_span_in_i32` 对应 `std::span<const int32_t>`，`std_span_inout_real32` 对应 `std::span<float>`。调用时传入固定长度数组，编译器从形状取得元素数，可写参数在调用成功后写回。C++ 返回的 span 可复制到 Y 提供的输出数组。使用这些绑定时，原生构建会自动选择 C++20。

结尾加长度可绑定固定范围，例如 `std_span_in_i32_3` 对应 `std::span<const int32_t, 3>`。固定数组在编译期匹配长度，切片在调用前检查。返回固定范围的 span 会复制成相同长度的 Y 定长数组。

`std_span_ref_in_i32` 对应 `const std::span<const int32_t>&`，可用于参数和返回值。对于 `const std::span<double>&`，用 `std_span_ref_inout_real` 保留底层元素的可写性。

`std_array_real_3` 对应 `std::array<double, 3>`，常量引用和可写引用分别写成 `std_array_ref_real_3` 和 `std_array_mut_real_3`。编译器会核对参数元素数。声明 `extern cpp std_array_real_3 sample();` 后，`auto values = sample();` 会直接得到长度为 3 的 `real` 数组，也可以写 `sample()[1]`。

固定长度数组可以用 `array_in_real`、`array_in_i32` 或 `array_inout_u8` 绑定。Y 调用只传一个数组或矩阵行，编译器会补上它的地址和元素数。可写参数正常返回后更新原数组。具名整数类型也支持，例如 `array_out_level`。

[C++ 适配示例](examples/native_cpp_adapter.y)用已有的 `utf8_encode` 和 `utf8_decode` 往返 Unicode 文本。C++ 适配层把 UTF-8 字节复制到 `std::string`，以 `ptr` 管理类实例，把结构体结果写入 Y 数组，并让 Y 主线程轮询后台回调的结果。缓冲区不足时保留结果，稍后可以重试。

```powershell
yc examples/native_cpp_adapter.y --target native --cc zig --native-source examples/native_cpp_adapter.cpp -o output/cpp-adapter.exe
```

| 类别 | 指令 |
| --- | --- |
| 内存与栈 | `ALLOC`、`MOV`、`LEA`、`SEA`、`ADDR`、`PUSH`、`POP`、`CLEAR`、`CHECKIDX`、`FRAME`、`CALL`、`RET` |
| 运算 | `ADD`、`SUB`、`MUL`、`DIV`、`MOD`、`AND`、`OR`、`XOR`、`NOT` |
| 比较和控制流 | `GREATER`、`LESS`、`EQUAL`、`LE`、`GE`、`RF`、`JMP`、`JPIF`、`JPNIF`、`NOP`、`EXIT` |
| 终端 I/O | `IN`、`OUT`、`OUTNUM`、`ERR`、`ERRNUM`、`FLUSH` |
| 主机服务 | `HOST`，通过名称选择服务，从 EBP 指向的位置读取参数，结果写入 EAX |
| 原生扩展 | `NCALL` 调用应用提供的适配函数，`FCALL` 按签名调用链接的 C 或 C++ 函数。都从 EBP 指向的位置读参数，并将结果写入 EAX |

主机服务与旧 IR 的兼容方式见 [IR ABI](docs/IR_ABI.md)。

当前重点是整数、控制流、函数、结构体和数组。

`working_directory(buffer, capacity)` 把当前目录写为 Unicode 码点并以 NUL 结尾。
成功返回码点数，容量不足返回 -2，其他错误返回 -1。失败时保留缓冲内容。

标准库 `stdio.y` 提供 `is_terminal(STREAM_STDIN)`、`is_terminal(STREAM_STDOUT)`
和 `is_terminal(STREAM_STDERR)`。连接终端时返回 1，重定向时返回 0，无效参数返回 -1。

## 调试

`yc program.y --target ir --debug-symbols -o program.ir` 在 IR 注释中保存函数、方法、变量名、数组维度、标量类型、只读引用和可定位的源码行。
重新打开时可用 `yc program.ir --from-ir --breakpoint Class.method` 按名称暂停。
也可使用 `--breakpoint "program.y:12"` 或调试器内的 `break program.y:12`。
同一行有多个可定位的语句时，会在每个语句的入口设置断点。宏展开生成的语句沿用调用宏的源码行。类型别名、常量和枚举展开时保留关联代码的源码行。
`step-line` 执行到另一个可定位的源码行，允许进入调用的函数。
`next-line` 会跨过调用，随后在当前函数或调用方的另一行暂停。`next` 每次执行一条 IR 指令。
这些注释对 VM 普通执行和原生构建没有影响。
调试时用 `print NAME` 查看函数参数或标量变量。同名时优先显示当前函数的变量。
用 `print buffer[3]` 查看数组元素。多维数组可写作 `print matrix[1][2]`。
对象字段可用 `print point.x`、`print samples[1].point.x` 查看，也可用于 `watch` 和断点条件。方法内可访问 `this`。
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
生成的原生符号对应 C 后端。Linux GDB 可通过 `yc debug-native --y-frames` 检查原生程序的 Y 函数调用帧和变量。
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

`yc program.y --profile-source reports/hotspots.json` 将主 VM 的指令数按源文件和行汇总，最常执行的行排在前面。报告包含被包含文件的源码行。VM 执行出错时也会写入出错前的计数，可结合 `--max-steps` 排查耗时循环。
统计以 JSON 写入标准错误，程序的标准输出和退出状态照常保留。
`break TARGET if score >= threshold[0]` 仅在条件成立时停下。条件可比较整数、小数、寄存器、当前作用域变量和数组元素。也可在启动时写 `--breakpoint "program.y:12 if score >= 2.5"`。
`eval score * 2 + threshold[index]` 按当前栈帧计算表达式。监视窗口、日志点和条件断点也支持只读的算术、比较和逻辑表达式。

`set score = 42` 修改暂停处的变量，例如 `set samples[1].scale = 2.5` 或 `set ready = true`。源码和带调试信息的 IR 都支持此命令。
`ignore` 只计条件成立的次数。变量无法解析时会在该位置暂停并显示原因。
`until TARGET` 在到达指定指令、函数或源码行时只暂停一次。普通断点仍有效。
`watch ADDRESS_OR_REGISTER` 监视一个内存地址或寄存器。值改变后，调试器在下一条
指令前暂停。`unwatch` 取消监视，`watchpoints` 显示当前监视列表。
`list` 显示当前指令前后的 IR，`breakpoints` 列出断点。由 Y 源码生成的
普通函数栈帧可用 `backtrace` 查看调用链中的 IR 返回位置。直接调试 Y 源码时，
调用链还会显示可解析的函数名和方法名。
使用 `--debug-commands FILE` 时，调试器从文件读取命令，程序继续从 stdin 读取输入。

## 测试与发布

[测试指南](docs/TESTING.md)列出了基础自检、标准库、工具链和原生回归的入口，也说明了如何复现随机测试。

运行 `python -X utf8 -m unittest tests.test_library_reliability` 可单独检查标准库。该套件用 Python 的精确分数、整数、二进制格式和字典作为参照，也覆盖读取中断、文件游标恢复、通道封口及资源替换。

[Y 工具链路线](docs/TOOLCHAIN.md) 记录编辑、调试、环境、库管理和交付的后续验收目标。

```sh
python -X utf8 tests/test_all.py
python -X utf8 tests/test_e2e.py
python -X utf8 -m unittest -v tests.test_cache tests.test_diagnostics tests.test_ir tests.test_native tests.test_remote_admin
python -m pip wheel --no-deps --wheel-dir dist .
```

GitHub Actions 在 Windows 和 Linux 上运行 VM 与原生用例，安装生成的 wheel 后再执行终端示例，并从同一 IR 交叉构建两种格式。源码发行前应确认项目的许可证和最低支持的目标系统版本，并在相应系统上运行测试。
