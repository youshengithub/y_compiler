# Y 运行观察台

在 VS Code 的 **运行和调试** 选择 **Y VM**，然后在命令面板执行 **Y: Open Runtime Inspector**。这个面板和 VS Code 内置的调用堆栈、变量视图使用同一个调试会话。当前版本也支持 Windows 的 **Y Native** 调试，需要 MSVC 和 Microsoft C/C++ 扩展。

## 跟踪两个线程

1. 打开 [runtime_inspector.y](../examples/runtime_inspector.y)，在 `add_charge` 中标有注释的 `return total;` 行设置断点。
2. 启动 **Y VM**。如果停在入口，按 F5 继续。两个工作线程进到断点后，可以分别选择它们，查看两个线程各自的 `total`。主线程在等待时会显示正在等哪个工作线程。
3. 在 `total` 为 `49` 的线程点 **Edit**，填入 `50`。用 **Resume thread** 可以只恢复当前 VM 线程。全部恢复后，正常输出的第一行从 `49` 变成 `50`，第二行还是 `77`。
4. 想看单步变化，可以另在 `total += charge;` 行设断点。暂停后点击 `total` 的槽位范围，再点 **Step over**，就能比较运算前后的值和十六进制字。点调用栈中的 **process_order**，可以展开父调用里的 `charges`。

槽位编号只在当前执行上下文中有意义。不同工作线程里编号相同的槽位可以容纳不同的值。Windows 原生调试能从后端取得地址时，内存面板也会显示原生地址。原生编辑需要编译器提供写权限信息，并且只对直接存放的数值局部变量开放。

## 记录运行事件

打开 **VM execution timeline**，点 **Start recording** 后再继续运行。可以按线程或事件类型筛选，也可以点一条有源码位置的事件到对应代码。程序退出后仍可查看最后 256 条事件，用 **Export JSON…** 可以把这一批事件保存到本机。

默认记录函数进入和返回、线程启动和退出、等待开始和结束，以及调试暂停与恢复。要观察与外界的交互，在开始记录前勾选 **Host and DLL calls**。时间线会附上服务名或导出的 C 符号以及调用耗时。

```mermaid
flowchart LR
    Y["Y 源码"] --> VM["Y VM"]
    VM --- Slots["槽位 · 参数、返回值、局部变量"]
    VM --> Host["HOST 指令"] --> Python["Python 宿主服务 · 文件、终端、网络、线程"]
    VM --> Foreign["FCALL · extern c"] --> CABI["ctypes 按 C ABI 传参"] --> DLL["本地 DLL 或 .so"]
```

使用 **Y VM** 调试显式声明的 `extern c` 时，在相应启动配置中填写 `vmLibraries`，例如 `"vmLibraries": ["./numbers.dll"]`。相对路径从该调试会话的工作目录解析。支持的 C 数据类型和完整示例见 [VM 动态库文档](VM_FFI.md)。
