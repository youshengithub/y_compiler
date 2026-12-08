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
`CHECKIDX index bound` 检查计算出的下标，长度可从内存中读取。固定长度数组形参通过基址传递，`int values[]` 这样的切片形参占两个单元，分别存放基址和元素数。

`SLICE base length start count width` 检查请求的子区间及来源的内存范围，EAX 返回新基址，EBX 返回元素数。`width` 以 Y 单元为单位。`start` 可以等于来源长度，此时 `count` 必须为零。
`CLEAR address count` 将指定的普通内存单元清零，count 使用正整数立即数。

`TSLICE text start count` 按码点返回拥有文本句柄。`TSTRIDE text start stop step omitted` 支持排除右边界和反向步长。`omitted` 的低两位分别表示省略起点和终点。零步长返回 `-3`，无效的单项切片返回 `-2`。生成的源码位置用于报告运算失败。

`TCMP left right` 比较两个有效文本值的 Unicode 码点序列，返回 `-1`、`0` 或 `1` 到 `EAX`。NUL 码点参与比较。两侧的共同前缀相同时，较短的文本排在前面。

`TCOUNT source needle` 把从左到右的非重叠匹配数写入 `EAX`。子串为空时返回原文本的码点数加一。

`TSPLIT source separator start [remainder]` 从 UTF-8 字节偏移 `start` 读取下一个字段，返回拥有文本句柄至 `EAX`，下一项的字节偏移至 `EBX`。若第四项非零，则把起点至末尾的全部文本作为最后一个字段。省略第四项继续按分隔符拆分。最后一项之后的偏移为 `-1`，从该偏移继续读取会得到句柄 `0`。

`TSPLITLN source start keepends` 以同样的寄存器约定返回下一行。CRLF 是一个换行，非零的 `keepends` 保留原换行符。到达末尾时返回句柄 `0` 和偏移 `-1`。负返回值表示失败，`EBX` 保持原起点。`-1` 表示分配失败，`-2` 表示偏移无效。

`TSTRIP source edges [characters]` 返回移除指定端点字符后的拥有文本句柄。`edges` 的 `1`、`2` 和 `3` 分别表示开头、结尾和两端，其他值返回 `-2`。省略 `characters` 使用 Unicode `White_Space` 属性。旧指令 `TTRIM source` 继续等同于 `TSTRIP source 3`。

`THOLD slot owner` 把新分配的文本挂到由栈槽 `slot` 指定的作用域，并在 `EAX` 返回文本视图。`TDROP slot` 释放该槽持有的文本并将槽清零。编译器在函数入口初始化这些槽，在正常结束、提前返回和错误传播时复用既有的作用域清理流程。

`FRAME` 从当前 `ESP` 开始保存调用者的 `ESP`、`EBP`、`EAX`、`EBX`、`EFG`、`ETP`，然后预留一个返回地址单元，并将 `ESP` 和 `ETP` 移到首个参数槽。参数入栈后，`CALL displacement` 写入返回地址、更新 `EBP` 并执行相对跳转。`RET` 恢复调用者的栈位置和栈帧，并保留 `EAX` 中的返回值。

返回对象的普通函数先接收结果区地址，再接收源码参数。方法在结果区地址之前接收 `this`。结果区由调用方预留，函数在 `defer` 清理前复制完整对象，返回时 `EAX` 保存该区域的地址。

带默认参数的直接调用在隐式参数之后传入实参个数，再传源码参数。省略的参数占预留的栈槽。函数只求值并初始化省略的参数。

## 主机服务约定

`HOST directory_create_text` 读取栈帧中的 UTF-8 路径。`EAX` 为 `1` 时创建成功，为 `0` 时已有普通目录。`-2` 表示目标被其他类型的条目占用，`-3` 表示缺少父目录，`-1` 表示无法创建或路径无效。

`HOST name` 按名称调用运行时服务。例如，`HOST file_open` 打开文件，`HOST tcp_connect` 建立连接，`HOST thread_start` 启动工作线程。服务从 `memory[EBP]` 起顺序读取参数，返回值写入 `EAX`。`src/ir.py` 的 `HOST_SERVICES` 定义服务名和参数个数，`lib/` 中的具名函数和方法定义参数顺序与返回值。

地址参数使用 Y 内存单元索引，文本长度使用 Unicode 码点数。二进制文件和 TCP 的普通数组每个单元存放一个 0 到 255 的字节。`try_read_line`、`try_read_int` 和 `write_text_stream` 接受普通内存或寄存器地址。输入写到 `EIP` 时，下一条指令从该值加一处执行。

`HOST text_length` 接收起始地址和容量，返回第一个零值的偏移量。找不到零值时返回容量，地址或容量越界时返回 `-1`。编译器用它为固定长度数组推导原生文本参数的长度。

`HOST parse_real_text` 接收文本值和输出单元地址，将完整的有限十进制字段转为 binary64。文本允许两端的 Unicode 空白及相邻数字间的下划线。成功写入位模式并返回 `1`，失败返回 `0` 并保留输出单元。

`HOST append_utf8_bytes` 接收可写字节缓冲区句柄和文本值。成功按 UTF-8 追加并返回写入的字节数，保留零码点。失败返回 `-1`，缓冲区的原有内容和长度保持原样。

`desktop_call` 由 Windows 原生运行时实现。VM 和其他平台返回 `-1`。

读取旧 IR 时，编译器会把 `SYS` 和数字服务编号转换成具名指令。例如，`SYS 1` 对应 `HOST file_open`。从 Y 源码生成的 IR 使用具名指令。未知服务名会在解析时报告错误。

`ByteBuffer.open(capacity)` 预留容量，逻辑长度从 0 开始。`append(data,count)` 可增长长度，`resize(size)` 扩展的部分用零填充。`read(offset,data,count)` 和 `write(offset,data,count)` 使用当前长度检查范围。每个缓冲区最多 256 MiB。句柄由创建它的线程使用，使用完调用 `close()`。

`ByteBuffer.crc32(offset,count)` 直接计算指定字节区间，空区间返回 0。`append_file(handle,count)` 从文件当前位置最多追加 count 字节，只增长实际读取的长度。`write_file(handle,offset,count)` 把缓冲区指定区间写向文件当前位置。两者返回实际传输字节数，失败返回 -1。

`ByteBuffer.append_buffer(source,offset,count)` 在当前线程的缓冲区之间追加字节，也允许追加自身已有的区间。帧流的 `receive_buffer_until` 只追加已完整收到的负载。超时或容量不足时，帧流保留接收进度，输出缓冲区及其报告长度保持原值。

`Crc32.update_buffer(handle,offset,count)` 将打包字节累加进当前校验值，可以和整数数组版 `update` 混用。出错时保留旧的校验状态。`FramedTcpStream.prepare_buffer` 读取指定缓冲区区间排队待发送的帧。`release` 只在帧之间移交套接字，并释放帧流的接收与发送缓冲区。

`NCALL name count` 调用构建时链接的原生符号 `y_ext_name`。C 适配函数接收由 `count` 个有符号 64 位单元组成的参数区和参数个数，返回一个有符号 64 位值。参数区在调用期间有效，适配函数通过只读指针读取。数据指针和结构体传递需要由适配文件处理。

`FCALL c name i32,i32` 调用一个接收和返回 `int32_t` 的 C 函数。`FCALL cpp metrics::score i32,i32` 按 C++ ABI 解析命名空间和参数签名。第三个操作数由返回类型及零个或多个参数类型组成，用逗号分隔。参数从 EBP 开始，每项占一个 64 位单元，结果写入 EAX。

较窄的整数参数在调用前检查范围。无符号 64 位数和 `void *` 保留位模式，指针的有效期由原生库管理。原生调用期间从 C++ 函数抛出的异常会转换成 Y 运行时错误。`void` 返回后 EAX 为零。VM 执行固定签名的 C 绑定时，可用 `--vm-library` 选择提供符号的本地动态库。调用的参数和返回类型仍由 `FCALL` 里保存的绑定信息决定。[VM 中支持的 C 签名](VM_FFI.md)

`std_vector_i32`、`std_vector_ref_i32` 和 `std_vector_mut_i32` 分别表示按值、常量引用和可写引用的 C++ 向量参数。参数在 IR 中占连续两个单元，依次为数组地址和元素数。向量结果追加两个单元，依次为输出地址和容量，EAX 返回写入元素数或容量不足时的 `-2`。Y 源码中的 `std_vector_real` 在 IR 中使用 `std_vector_f64`，元素保存 binary64 位模式。

`std_span_in_T`、`std_span_out_T` 和 `std_span_inout_T` 使用相同的地址和长度槽，原生参数类型为 `std::span`。返回 span 时，调用代码在释放临时存储前将元素复制到 Y 输出数组。带 `real32` 的向量和 span 在 Y 侧按 binary64 保存，原生边界逐元素转换为 binary32。

`std_array_T_N`、`std_array_ref_T_N` 和 `std_array_mut_T_N` 表示固定长度的 C++ 数组，IR 核对参数长度等于 `N`。Y 源码可以直接使用它们的返回值。生成的调用入口提供输出地址和容量，调用方收到可按值复制的 Y 数组。

`f32` 和 `f64` 各占一个 Y 单元。`f32` 的高 32 位为零，低 32 位保存 IEEE 754 binary32 的位模式。`f64` 使用整个单元保存 binary64 位模式。原生调用前后按位复制，C/C++ 编译器按目标 ABI 负责浮点参数和返回值的位置。`f32bits(...)`、`f64bits(...)` 把十进制字面量直接舍入成对应位宽，舍入方式为就近取偶。

`FADD`、`FSUB`、`FMUL` 和 `FDIV` 按 binary64 运算。像整数二元指令一样，它们读取左侧目的操作数并将结果写回该位置。运算产生的 NaN 统一为 `0x7ff8000000000000`。除以正零或负零时按 IEEE 754 返回带符号的无穷或 NaN。`FNEG` 翻转符号位，`I2F` 将整数转换为 binary64，`F2I` 向零截断，超出有符号 64 位整数范围时报告错误。

`FEQUAL`、`FLESS`、`FGREATER`、`FLE` 和 `FGE` 对 binary64 进行比较，并按普通比较指令的规则设置 `EFG`。任何带 NaN 的上述比较都为假。`OUTF64` 将 binary64 写为最多 17 位有效数字的十进制文本。原生格式化按精确的二进制值取最近的十进制结果，遇到正中时取偶，与虚拟机使用相同的舍入规则。

`FSQRT` 对 binary64 取平方根，保留带符号的零，将负数和 NaN 转成标准 NaN。

`F64TOF32` 把 binary64 按就近取偶转换成一个零扩展的 binary32 位模式。`F32TOF64` 检查输入在无符号 32 位范围内，再转换成 binary64。Y 源码的 `real32` 外部声明在调用前后使用这些指令，原生签名仍保存为 `f32`。

通过 Y 源码中的 `#include c`、`#include cpp` 或命令行的 `--native-c-header`、`--native-cpp-header` 指定头文件后，生成代码使用其中的声明。源文件指定的头文件写入 IR 的 `// y-native-header c "<stdlib.h>"` 等注释。引号路径在导出 IR 时保存为解析后的绝对路径。C 用函数指针类型检查签名，C++ 用目标函数指针类型选择重载和可推导的模板实例。

`// y-native-cpp-feature char8_t` 等注释保存外部声明所需的 C++ 特性。原生构建读取这些注释以及 `FCALL` 使用的签名，并为头文件选择足够的 C++ 版本。这也适用于程序本次未调用的声明，以及从保存的 IR 重新构建程序。

C++ 对象绑定通过 `FCALL cpp.new`、`cpp.method`、`cpp.const_method` 和 `cpp.delete` 表达。成员调用可添加 `.lvalue` 或 `.rvalue`，对应 C++ 的 `&` 和 `&&`。构造和释放操作的目标是类名，成员调用的目标是类限定的成员名。成员调用的首个参数为对象指针，后续参数按成员签名传递。生成代码使用成员函数指针选择重载，成员调用的空指针在调用前报告错误。构造返回的指针由调用方持有，通过同类型的释放绑定回收。构建这些调用需要 C++ 头文件。

`bool` 的参数值为 0 或 1，`char` 的参数范围由目标 C/C++ 工具链的 `CHAR_MIN` 和 `CHAR_MAX` 决定。

文本参数从两个 Y 槽读取首地址和码点数。`cstr` 传给原生函数的类型是 `const char *`，UTF-8 缓冲区以零结束，输入中的 U+0000 会报错。`utf8` 展开为 `const char *, size_t`，保留内嵌 U+0000。C++ 另有 `std_string`、`std_string_ref` 和 `std_string_view`，它们同样按长度保留内容。临时缓冲区、引用和视图在本次调用期间有效。

`wcstr` 使用以零结尾的 `const wchar_t *`，`wide_span` 使用 `const wchar_t *, size_t`。宽字符参数长度按原生单元数计，Windows x64 上使用 UTF-16，Linux x64 上使用 32 位码点。`wcstr`、`wcstr_mut`、`std_wstring`、`std_wstring_ref` 和 `std_wstring_view` 的结果复制成 Y 码点，返回值和输出容量均按 Y 单元计。

`cstr`、`cstr_mut` 和三种 C++ 字符串类型也可以作为返回类型。Y 调用在正常参数后再传两个槽，分别是输出地址和容量。返回非负值时表示复制了多少码点，按实际数量写入。`-1` 表示空指针或无效 UTF-8，`-2` 表示容量不足，`-3` 表示无法分配转换缓冲区。失败时保留输出数组。返回的 C 指针由原生库负责管理。

`record[div_t/i32:quot/i32:rem]` 表示原生 `div_t` 的两个字段。`record[struct:Point/i32:x/i32:y]` 使用 C 的结构体标签。每个记录参数占一个 Y 槽，保存数组首地址。记录结果在参数末尾追加一个输出地址槽，返回写入的单元数。嵌套结构体和固定长度数组分别按声明顺序及下标顺序展开。例如 `record[struct:Shape/array[record[struct:Point/i32:x/i32:y]/3]:vertices/i32:color]` 占七个单元。原生结构体的填充字节由 C/C++ 编译器处理。此类绑定需要对应的 `--native-c-header` 或 `--native-cpp-header`。

`extern record value` 声明的 Y 对象使用同一套记录布局。返回值的调用入口提供输出地址槽，使 Y 调用方可以直接使用对象。记录字段可声明为 `real` 或 `real32`，IR 保留这两个类型名。两者的 Y 单元都保存 binary64，`real32` 在原生边界转换为 `float`。

原生容器的元素也可以是 `record[...]`。长度槽记录对象个数，边界检查用对象个数乘以记录的 Y 单元数。原生适配代码逐对象复制字段。

 `pointer[struct:tm]` 和 `pointer[const/struct:tm]` 对应 `struct tm *` 和 `const struct tm *`，各占一个 Y 单元。C++ 类型可以用限定名，例如 `pointer[demo::Packet]`。命名指针也能作为记录字段，原生函数及字段的指针类型通过头文件检查。

`scalar[u32/DWORD]` 和 `scalar[u8/demo::Code]` 各占一个 Y 单元。原生头文件决定类型，声明的整数位宽和符号必须匹配。C 标签支持 `scalar[i32/enum:Status]`。

`in_i32`、`out_i32`、`inout_i32` 对应 `const int32_t *` 或 `int32_t *`，`ref_i32`、`constref_i32` 对应 `int32_t &` 或 `const int32_t &`。也可用 `out_scalar[u32/DWORD]` 或 `ref_record[struct:Point/i32:x/i32:y]` 等签名。参数槽保存普通 Y 单元的地址，宿主用对应类型的临时对象调用。类型相同并指向同一地址的参数共享原生临时对象，可写参数在原生调用正常返回后写回。指针或引用仅借给本次调用。C++ 返回标量引用时，将引用指向的值放入 `EAX`。返回记录引用时，在参数末尾追加输出记录地址。

`span_in_u8`、`span_out_u8` 和 `span_inout_f32` 分别把 Y 地址和元素数展开为 `const uint8_t *, size_t`、`uint8_t *, size_t` 和 `float *, size_t`。转换借助本次调用的临时缓冲区。整数读取和内存边界在调用前检查，可写参数在调用正常结束后写回。完全重合的同类型缓冲区共享临时存储，有重叠但地址、长度或类型不同的视图会被拒绝。

`FCALL c printf i32,cstr,...,i8,f32` 表示 C 变参函数，固定参数只有格式字符串。省略号后的类型描述实际调用参数，省略号本身不占 Y 槽。编译器按原生变参规则完成参数提升。格式字符串和其他变参约定由绑定方保证。

`callback[i32/i32]` 表示接收一个 `int32_t` 并返回 `int32_t` 的函数指针参数。也可使用命名指针或具名整数，如 `callback[i32/pointer[const/void]/pointer[const/void]]`。Y 参数槽保存 Y 函数的入口指令编号，生成的原生调用向库传入一个有对应签名的转接函数。转接函数为 Y 回调分配栈帧，复制参数，并在回调结束后恢复调用点的寄存器。回调限制在主 Y 线程发起的原生调用内，库通过同一线程同步调用。异步接口可由 C++ 回调保存结果，再由 Y 轮询。

浮点回调的签名可以使用 `real` 或 `real32`，例如 `callback[real32/real32]`。转接函数把 `float` 参数扩展到 Y 使用的 binary64，并把 Y 返回值舍入为 `float`。`real` 对应原生 `double`，直接传递 binary64 位模式。

`cells_in` 和 `cells_out` 各占两个 Y 参数槽，依次是数组首地址和单元个数。它们分别展开为 `const int64_t *, size_t` 和 `int64_t *, size_t`。生成的调用检查整个区间。指针在本次调用期间有效，可直接读或写其中的 Y 单元。长度以单元计，字符串或打包字节的转换由适配层处理。

普通线程会继承一份启动时的 Y 内存副本，可共享主机同步对象的句柄。
文件、目录和 TCP 套接字句柄归打开它们的线程所有。GUI 和 stdin 由主线程使用。
可用 `--native-debug` 生成原生行表，
用 `--debug-symbols` 或 `--backtrace-on-error` 调试 VM 及工作线程。
启用 `--native-debug` 后，原生运行时错误还会显示对应的源码文件和行号。

调试导出的可选 `// y-array SCOPE NAME SLOT direct|ref DIM...` 注释描述数组维度。
直接数组从槽位开始，数组形参的槽位保存基址。注释不占 IR 指令索引。
`// y-variable SCOPE NAME SLOT ref` 表示该槽保存数值引用的地址。调试器解引用后显示实际变量值。
`// y-block START END DEPTH NAME SLOT [direct DIM...|ref [DIM...]]` 描述块内变量。其范围为左闭右开的指令区间。标量和数组注释都可在末尾带上 `real`，让调试器按 binary64 读取相应单元。

`// y-object SCOPE NAME SLOT direct|ref object LAYOUT` 描述对象。`LAYOUT` 保存类名、单个对象的单元数、数组形状和字段布局。块内对象也可使用同样的布局。查看对象字段时，调试器先解析作用域内的根对象，再依次计算数组下标和字段偏移。
