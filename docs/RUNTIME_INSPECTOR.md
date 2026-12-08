# Y 运行观察台

在 VS Code 的 **运行和调试** 选择 **Y VM**，然后在命令面板执行 **Y: Open Runtime Inspector**。这个面板和 VS Code 内置的调用堆栈、变量视图使用同一个调试会话。当前版本也支持 Windows 的 **Y Native** 调试，需要 MSVC 和 Microsoft C/C++ 扩展。

## 跟踪两个线程

1. 打开 [runtime_inspector.y](../examples/runtime_inspector.y)，在 `add_charge` 中标有注释的 `return total;` 行设置断点。
2. 启动 **Y VM**。如果停在入口，按 F5 继续。两个工作线程进到断点后，可以分别选择它们，查看两个线程各自的 `total`。主线程在等待时会显示正在等哪个工作线程。
3. 在 `total` 为 `49` 的线程点 **Edit**，填入 `50`。用 **Resume thread** 可以只恢复当前 VM 线程。全部恢复后，正常输出的第一行从 `49` 变成 `50`，第二行还是 `77`。
4. 想看单步变化，可以另在 `total += charge;` 行设断点。暂停后点击 `total` 的槽位范围，再点 **Step over**，就能比较运算前后的值和十六进制字。点调用栈中的 **process_order**，可以展开父调用里的 `charges`。

选中正在等待的线程时，**Wait chain** 展开目前已知的等待关系。可以点链中的线程直接跳过去检查。如果链条回到了已经出现的线程，面板会标出 **Circular wait**。通道、屏障等没有确定目标的等待会停在对应资源处。

用 **Find variables** 按名称、值或类型查找当前页和已展开的子项。变量超过一页时，用 **Next variables** 或 **Previous variables** 翻页。VM 中勾选 **Changed since last pause**，就能聚焦同一次函数调用前后发生变化的变量。

需要跨几次单步比较时，先打开要看的变量或原始内存页，再点 **Pin this pause**。后续停在同一次函数调用中时，观察台会用固定的值比较。点 **Use previous pause** 可以恢复逐次比较。固定基准包含当时已加载的值和已经读过的内存页。

想同时试等待链和固定基准，可以运行 [runtime_inspector_threads.y](../examples/runtime_inspector_threads.y)。在 `update_total` 的第一个 `total += 1;` 设置断点。主线程等待中转线程，中转线程等待断在 `update_total` 的工作线程。固定 `total` 为 `49` 的暂停后，单步两次能看到 `51` 与 `49` 的差异。继续运行会输出 `51`。

槽位编号只在当前执行上下文中有意义。不同工作线程里编号相同的槽位可以容纳不同的值。Windows 原生调试能从后端取得地址时，内存面板也会显示原生地址。原生编辑需要编译器提供写权限信息，并且只对直接存放的数值局部变量开放。

如果 VM 能读到至少两个调用帧的槽位边界，**Call stack** 上方会按地址顺序画出各帧。块长随该帧的槽位数变化，可以从图中直接选择某一层调用，再查看下面的变量和 **Stack storage**。

## 记录运行事件

打开 **VM execution timeline**，点 **Start recording** 后再继续运行。可以按线程或事件类型筛选，也可以点一条有源码位置的事件到对应代码。程序退出后仍可查看最后 256 条事件，用 **Export JSON…** 可以把这一批事件保存到本机。

图形时间线的每一行代表一个线程，横轴是开始录制后的时间。点标记可以筛到这段时间内的事件。数字表示聚在一起的事件数，清除时间选择后会回到完整列表。等待和外部调用用不同颜色的线表示，虚线表示只有部分区间被录到。列表选择 **Longest first** 可以优先查看完整的长等待和耗时较高的外部调用。导出的 `us` 是微秒时间戳，`ms` 保留原来的毫秒值。

默认记录函数进入和返回、线程启动和退出、等待开始和结束，以及调试暂停与恢复。要观察与外界的交互，在开始记录前勾选 **Host and DLL calls**。时间线会附上服务名或导出的 C 符号以及调用耗时。图上的时间按实际经过的时间计算，包含程序在断点停住的时间。

```mermaid
flowchart LR
    Y["Y 源码"] --> VM["Y VM"]
    VM --- Slots["槽位 · 参数、返回值、局部变量"]
    VM --> Host["HOST 指令"] --> Python["Python 宿主服务 · 文件、终端、网络、线程"]
    VM --> Foreign["FCALL · extern c"] --> CABI["ctypes 按 C ABI 传参"] --> DLL["本地 DLL 或 .so"]
```

使用 **Y VM** 调试显式声明的 `extern c` 时，在相应启动配置中填写 `vmLibraries`，例如 `"vmLibraries": ["./numbers.dll"]`。相对路径从该调试会话的工作目录解析。支持的 C 数据类型和完整示例见 [VM 动态库文档](VM_FFI.md)。
