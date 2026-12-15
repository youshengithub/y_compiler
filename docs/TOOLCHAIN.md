# Y 工具链路线

开发者应能用同一份项目清单完成编辑、构建、调试、测试和交付。编辑器与命令行共用编译器、构建配置和锁文件。阶段验收使用真实项目，从全新目录恢复后重新运行测试。

语言和工具链的目标使用方式见 [Y 的语言与开发体验设计](DESIGN.md)。

## 开始使用

在[网页版实验室](https://youshengithub.github.io/y_compiler/learn.html)可以直接编译、运行和单步调试。要导出离线报告，在仓库运行 `python main.py learn`，打开 `output/learn.html`。[课堂实验指南](LEARN.md)

用 Python 3.11 或更新版本安装发行目录里的 `.whl`。安装完成后，使用 `yc --version` 检查；也可以用 `python -m ycompiler --version` 确认当前 Python 环境中的版本。在 VS Code 扩展视图中选择 **Install from VSIX** 安装同一发行目录里的 `.vsix`。

从空目录开始可以生成一个项目，并分别验证 VM 和本机程序。

```sh
yc init hello-y
cd hello-y
yc run
yc test --target both
```

已有 `y.env.lock.json` 或 `y.lock.json` 的项目用 `yc sync` 恢复。离线发行目录可以同时放编译器 wheel 和 `yc lib fetch -o dist` 导出的 `.ylib`，从项目目录执行 `yc sync --from-directory dist`。在 VS Code 中选择 **Y: Restore Locked Project from Directory** 可完成同样的恢复。

已安装的库文件损坏或被手工改动时，可以用 `yc sync --repair --from-directory dist` 从原锁定包恢复。`yc lib sync --repair --bundle-dir dist` 只恢复库。Y 校验锁定包的 SHA-256，验证替换文件后才更新安装目录，并把原来的目录保存在 `.y/library-backups/`，便于取回本地改动。

应用模板直接用 `println` 输出问候语。编译器按源码中的使用载入标准库。用 `yc check` 验证该写法，用 `yc run --vm` 运行，也可以用 `yc test --target both` 核对原生输出。

用 `yc sync --check-native` 在恢复后检查 C 与 C++。用 `yc env run --locked -- test --locked` 通过锁定的编译器运行测试，同时核对 Y 库锁。如果更新编译器但版本号与以前相同，仍需用新 wheel 创建项目环境并重新执行 `yc env lock`。两份 wheel 的 SHA-256 用于区分具体构建。

用 `yc lib tree` 查看依赖图，`yc lib why 库名` 查到引入某个依赖的路径。用 `{ version = "^1.2.0" }` 声明从镜像解析的依赖，`yc lib lock` 会为直接和传递依赖统一选择兼容版本。镜像中有新版时，可通过 `yc lib outdated` 查看直接依赖，再用 `yc lib upgrade` 升级指定库，或用 `yc lib lock --update` 重新选择符合范围的镜像依赖。

从 `yc lib index` 生成的目录可以直接查询和安装，例如 `yc lib add measure --index ./packages`。搜索、锁定、升级、收集归档与恢复也可使用同一个本地目录。如果把目录写入 `[registry]` 的 `index`，相对路径按项目清单的位置解释。

当镜像发布了 `1.2.0+portable` 和 `1.2.0+optimized` 这样的同版本构建，`yc lib add` 和 `yc lib upgrade` 会先验证每个构建能否与项目依赖共存。只有一个构建可用时会自动选用。多个构建都可用时，用完整版本指定所需构建，例如 `yc lib add measure@1.2.0+portable`。

如果待更新的库依赖另一个库，并且另一个库的同版本构建都兼容，错误会指出需要选择的传递依赖。例如可以在项目清单的 `[dependencies]` 下添加 `core = { version = "2.0.0+portable" }`，再重试。

准备把几个依赖一起更新时，先运行 `yc lib upgrade measure report --dry-run` 查看可共存的版本。预览支持本地归档和镜像版本选择器。库归档暂存在工作目录中用于校验，结束时清理。加 `--json` 可将版本结果传给脚本。

## 已有入口

- **编辑和检查**。VS Code 扩展和 `yc lsp` 提供补全、参数提示、定义和引用跳转、重命名、添加包含文件的快速修复和 `auto` 类型提示。支持增量同步的语言服务器可接收单次编辑的变更范围。命令行可用 `yc fmt --check .` 检查格式。
- **调试和定位**。Y VM 支持断点、单步、查看加载的源码与线程，以及在变量或监视窗口修改当前栈帧的标量。Linux 原生程序可通过 GDB、LLDB 或 VS Code 的 LLDB 调试配置暂停。Windows 在 VS Code 的「运行和调试」选择 **Y Native** 配置后按 **F5**，也可用 **Y: Debug Native with Visual Studio** 调试当前 Y 文件。在 **Y Locals** 查看暂停时的 Y 局部变量。保存改动后，从调试栏选择 **Restart** 可以重新编译并继续调试。终端可用 CDB 调试 MSVC 生成的 PDB。通过 `--profile-source` 可统计 VM 源码执行。
- **环境和测试**。`yc env` 为每个项目管理 Y 和 Python 版本。`yc sync` 恢复锁定的环境和库，可在恢复后检查 C、C++ 工具链。命令行和 VS Code 都能从同一离线目录恢复两份锁。`yc test` 支持 VM 和原生程序、监听变更以及 JUnit 输出。
- **库与交付**。`yc lib` 管理本地依赖、包文件和静态镜像，支持按锁恢复、查询依赖来源、检查更新，以及在指定版本范围内联合升级。原生依赖可通过项目配置、pkg-config 或现有 C/C++ 工程的编译数据库接入。

项目用例的 `timeout` 按运行方式分别计算，包含编译和执行。在 Linux 上，测试超时会清理该步骤进程组内的子进程，并行测试期间按 Ctrl+C 会结束正在运行的用例并取消排队的用例。`yc test --watch` 也会监听 `project.source` 声明的源码。写入 `project.output` 声明的生成文件本身不会触发重跑。

同一份预览 wheel 已在 Windows 和 Linux 的新环境安装。用同一个离线发行目录可还原项目的两份锁，并用 MSVC、GCC 或 Clang 运行原生测试。Linux ARM64 的 glibc 与 musl 构建已在 QEMU 中运行。Windows 的 VS Code 已实测原生断点、单步和 Y 局部变量更新。

在 Windows 原生调试会话中，`F10`、`F11` 和 `Shift+F11` 分别在 Y 源码上步过、进入和跳出。设置断点后可与源码单步交替使用。原生和虚拟机调试都可预览字节缓冲区及片段的长度、起始位置和前段十六进制数据。

## 后续验收

1. **环境恢复**。让环境检查给出缺失 Python、C/C++ 工具链和系统库的具体安装信息。把已通过的跨平台恢复流程加入持续回归。
2. **编辑与调试**。让补全和跳转覆盖复杂泛型、更多作用域和未完成代码。用跨文件的日常调试操作检查调用栈和变量查看能力。
3. **依赖与分发**。用更大的依赖图评估求解速度及冲突诊断。评估面向社区的公开镜像，并保持离线恢复的可复现性。
4. **编译器与互操作**。为类型推导和 C/C++ 绑定增加可重复的跨平台测试，覆盖 GCC、Clang、MSVC 和 Linux ARM64。用具备真实依赖的库验证自动导入、链接、退出状态和诊断，说明仍需显式声明的接口。

具体命令和配置见项目 README。

使用集合语法可以从 [列表、字典和元组实验](../manual%20book/examples/workbook/collection_loops.y) 开始。从源码根目录执行 `yc run --vm "manual book/examples/workbook/collection_loops.y"`，再使用 `yc run --run-native` 跑同一个文件。随书的实测记录注明平台和输出。
