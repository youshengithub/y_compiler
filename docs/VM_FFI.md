# 在 VM 中调用本地动态库

Y 的 VM 可以使用现有的 `extern c` 声明调用本机 C 动态库。运行时用 `--vm-library FILE` 选择库文件，声明中的参数和返回类型须与 C 头文件一致。库中的代码与 VM 进程拥有相同权限，请使用可信的库文件。

下面的 C 文件可以编译成 Windows DLL 或 Linux 共享库。

```c
#include <stdint.h>

#ifdef _WIN32
__declspec(dllexport)
#endif
int32_t plus_five(int32_t value) {
    return value + 5;
}
```

保存为 `numbers.c`，用对应平台的命令生成动态库。

```powershell
# Windows，使用 Zig
zig cc -target x86_64-windows-gnu -shared numbers.c -o numbers.dll
```

```sh
# Linux，使用本机 C 编译器
cc -shared -fPIC numbers.c -o libnumbers.so
```

把调用代码保存为 `example.y`。

```y
extern c i32 plus_five(i32 value);
println(plus_five(37));
```

```text
# Windows
yc run --vm example.y --vm-library ./numbers.dll
# Linux
yc run --vm example.y --vm-library ./libnumbers.so
```

两种调用都输出 `42`。也可以给声明起别名，例如 `extern c i32 add(i32 value) as plus_five;`。保存 IR 后用 `yc example.ir --from-ir --vm-library FILE` 运行，库路径由每次 VM 调用提供。

在 VS Code 中可以把同一个库放入 **Y VM** 启动配置的 `vmLibraries`。运行观察台的 **VM execution timeline** 启用 **Host and DLL calls** 后，会分别记录 Python 宿主服务和动态库调用。记录包含服务名或 C 符号、源码位置和调用耗时，参数和返回值仍可通过普通调试视图查看。

库模块可以把 `extern c` 声明留在模块中，用普通的 `export` 函数包装调用。运行使用该模块的项目测试时，也可以用 `yc test --vm-library FILE`。加上 `--watch` 后，创建、替换和移除选定的库文件都会触发重新测试。

## 支持的 C 签名

- 固定参数个数的 C 函数。参数可以是 `i8` 到 `i64`、`u8` 到 `u64`、`bool`、C 的 `short`、`c_int`、`long`、`llong` 及各自的无符号类型，以及 `size_t`、`ptrdiff_t`、`intptr_t`、`uintptr_t`。
- 用 `real` 和 `real32` 对应 C 的 `double` 和 `float`。用 `f64` 和 `f32` 按位模式传递同样的 C 类型。
- 返回类型可以是上述任一标量或 `void`。64 位无符号结果保留全部位，最高位为 1 时显示为 Y 的负整数。
- 文本输入可以用 `auto_cstr` 传 UTF-8 零结尾文本，或用 `auto_utf8` 传 UTF-8 数据与字节数。在这两种参数里，普通引号和 `u8` 引号使用相同的文本转义。VM 调用 `auto_cstr` 时拒绝内嵌零字节，`auto_utf8` 会保留它。`cstr` 和 `utf8` 接受 Unicode 码点数组和码点数。VM 提供独立的临时缓冲区，库需在当前调用中读完。
- `in_i32`、`out_i32`、`inout_i32` 等标量参数对应 C 的标量指针。调用时可传 `&value`。同一单元的同类型引用共享临时值，正常返回后更新可写的单元。
- `array_in_i32` 和 `array_inout_real32` 等参数接收 Y 数组或切片，传给 C 指针及元素数。`_count_u8` 等后缀可指定计数类型。同一区间的同类型参数共享单个临时数组。可写结果只更新声明的切片。
- `packed_span_in_u8` 和 `packed_span_inout_u8` 接收 `bytes::Span`。可写缓冲区的重叠切片在调用中保持别名关系，字节字面量用于只读形参。所有临时指针和借用都应在本次 C 调用中用完。

C++ 对象、通用原生地址、回调、结构体、可变参数和变量绑定由原生目标处理。

## 查找与释放

可以重复传入 `--vm-library`。相对路径以命令执行目录为准。VM 把每个选定文件转换成绝对路径，在首次调用 C 函数时打开库，随后复用已绑定的函数。在同一个运行过程里，同名符号只允许绑定到一个 C 签名。两个库路径通过共享依赖找到同一个函数时，可以正常调用。找不到库或符号、同名符号有多个不同实现以及参数超出范围时，VM 会报告错误。[Linux 动态符号查找规则](https://man7.org/linux/man-pages/man3/dlsym.3.html)

Windows 加载依赖时使用被选库所在目录和系统目录。Linux 共享库的依赖交给本机动态加载器处理。库可以在两次调用之间保存状态，VM 执行结束时释放此次执行取得的库引用。库实际退载的时机由系统的动态加载器决定。[Python ctypes 调用约定](https://docs.python.org/3/library/ctypes.html) · [Windows 动态库加载规则](https://learn.microsoft.com/en-us/windows/win32/api/libloaderapi/nf-libloaderapi-loadlibraryexw)

保存 IR、收集覆盖率或生成性能报告时，请使用独立的输出文件。编译器会保护读取的 Y 源文件以及通过 `--vm-library` 选定的库文件。

用软件模拟器运行仓库的 FFI 测试时，可以设置 `Y_FFI_TEST_TIMEOUT_SCALE=4`，将测试进程、库编译和监听等待的时限放大到四倍。覆盖率测试使用 `Y_COVERAGE_TEST_TIMEOUT_SCALE`。两个设置的默认倍数为一，独立运行 Y 程序或项目测试时仍沿用各自的超时设置。
