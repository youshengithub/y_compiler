# Y 的测试

在源码根目录使用 Python 3.11 或更高版本运行。下面两条命令分别运行基础自检和完整的 `.y` 源码用例。

```sh
python -X utf8 tests/test_all.py
python -X utf8 tests/test_e2e.py
```

完整源码用例通过 `yc` 的命令行入口运行。它们检查控制流、类型推导、泛型、重载、作用域、异常清理、集合语法和 Unicode 文本。每个用例核对退出状态和完整输出。

源码用例默认给每次编译和运行 45 秒。并行运行多套测试时可以用 `python -X utf8 tests/test_e2e.py --timeout 90` 调整每个用例的时间预算，虚拟机另有独立的指令步数上限。

源码用例也可以检查可选的紧凑 IR 路径。该模式在可证明安全时移除不可达指令，并验证程序输出仍与用例预期一致。

```sh
python -X utf8 tests/test_e2e.py --compact-ir --timeout 90
```

## 标准库和工具链

```sh
python -X utf8 -m unittest -v tests.test_usability tests.test_text_boundaries tests.test_unicode_case tests.test_numeric_contracts
python -X utf8 -m unittest -v tests.test_unicode_normalization
python -X utf8 -m unittest -v tests.test_hash
python -X utf8 -m unittest -v tests.test_line_coverage
python -X utf8 -m unittest -v tests.test_vm_foreign
python -X utf8 -m unittest -v tests.test_collection_contracts
python -X utf8 -m unittest -v tests.test_value_semantics
python -X utf8 -m unittest -v tests.test_library_contracts tests.test_library_reliability
python -X utf8 -m unittest -v tests.test_data_formats tests.test_json_document tests.test_calendar_contracts
python -X utf8 -m unittest -v tests.test_library_versions tests.test_library_resolution tests.test_library_catalogs tests.test_project_tools
python -X utf8 -m unittest -v tests.test_cache tests.test_diagnostics tests.test_ir tests.test_editor
```

- **文本和数字**会和 Python 的字符串、整数及精确分数对照。覆盖常量及运行时切片、UTF-8 边界、每种整数进制、定点运算和舍入、范围迭代。浮点解析会检查有符号零、次正规数、舍入边界、溢出、完整文本校验，以及从保存的 IR 再构建。
- **Unicode 大小写**覆盖会扩展成多个字符的映射、希腊语词尾 sigma、组合字符、补充平面和内嵌零码点。测试校验内置表的全部索引，也把原生程序从保存的 IR 重新构建后与 Python 对照。
- **Unicode 正规化**核对四种标准形式、组合附标顺序、阻挡规则、韩文音节、兼容字形、零码点和长组合序列。测试还检查数据表可以重新生成，以及临时缓冲区分配失败后的重试。
- **分行和文本清理**与 Python 对照所有换行符、原始换行保留、左右清理、前后缀移除和嵌入零码点。测试核对码点数与 UTF-8 字节数，验证内存分配失败后可以重试，以及旧的文本清理 IR 继续可用。
- **集合和内存**覆盖字典扩容、删除和重建，遍历快照，列表的追加、弹出、切片和排序，字节顺序、已释放资源的使用限制、重叠复制和通道的并发读写。文本排序与 Python 对照，检查非 ASCII 字符、零码点、降序、副本生命周期和写入失败恢复。
- **稳定排序**核对相同排序键在正反两个方向的相对次序，覆盖二进制浮点的有符号零和 NaN 载荷、归并边界、保存的 IR 及排序存储写入失败后的原列表。
- **输入输出**覆盖命令行选项、文件游标、错误后能否重试、多进程追加、子进程的两路输出以及本机 HTTP 传输。CSV 和 JSON 测试对照 Python 生成的 UTF-8、引号、换行和嵌套数据，并检查缓冲区不足时相邻数据、无效 UTF-8 的错误位置和 JSON 文件的原子替换。HTTP 测试的服务在本机回环地址上启动并自动关闭。
- **递归文件匹配**对照 Python 在各深度枚举的实际目录，覆盖隐藏文件、Unicode 路径、模式长度上限、循环链接、空结果和读取失败。分配失败用例会检查重新尝试时最多保持一个打开的目录。
- **目录创建**覆盖父目录缺失、已有目录重试、文件占用中文路径、非法名称和多个实际程序同时建立同一个目录树。
- **文件行读写**核对 UTF-8 字节上限、行结束符、空文件、保留原始换行及写入失败后的旧文件内容。原生测试还检查同一读取器在文件末尾等到新增内容后，能继续读取行和字节。
- **SHA-256**覆盖已知摘要、与 Python 独立对照、填充块边界、零字节、复制后的独立状态、中途读取失败和恢复。原生测试重新加载保存的 IR，并比较文本和 32 字节结果。
- **编码转换**将 Base64、十六进制和 URL 组件与 Python 对照，覆盖空输入、分块边界、零字节、非 ASCII 输入、填充位以及解码后的 UTF-8。失败用例核对目标切片外的原始内容和已有缓冲区长度。原生测试重新加载保存的 IR，再核对完整输出。
- **日常数据读写**将 JSON 基本值与数组编码、URL 表单的空格与字面加号、CSV 自定义分隔符与 Python 对照。JSON 核对文件开头的 UTF-8 标记、负零、有限浮点往返、Unicode 键和坏值失败时的原文件。CSV 核对引号内的分隔符、多行字段、空列、错误分隔符和已有目标文件。
- **日期和时区**检查内置时区表的全部索引和转换点。安装有 IANA 时区数据时，用 Python 对照跨年、世纪边界、半小时夏令时和跨日期变更。Windows 的 Python 可通过 `tzdata` 包提供这份参考数据。
- **工具链**覆盖项目清单、包锁、传递依赖回退、缓存、诊断位置、编辑器的语言服务与调试协议。
- **库版本求解与恢复**覆盖同版本多个构建的全图检查、宽依赖图、恢复包的精确摘要、备份保留和发布失败回滚。
- **项目测试命令**覆盖并行与精确筛选、测试文件输入、文本输出和逐字节输出、带差异偏移的 JUnit 报告，并验证报告路径不会覆盖项目清单、测试源码或测试数据。
- **源码覆盖率**核对直接执行、缓存执行与带调试位置的 IR 输出。用例验证已执行和未执行的分支位置、已完成工作线程、运行失败时的部分报告、并行项目用例合并，以及报告路径对源码与输入文件的保护。
- **VM 动态库**现场构建 C 测试库并校对数值、UTF-8、标量写回、数值切片和 packed 字节切片。测试包括同一存储的别名、边界和类型错误、库文件及报告路径保护、工作线程、项目覆盖率和显式加载。
- **具名调用与默认值**校验调用方的实参按书写顺序求值，实际省略的默认表达式按声明顺序求值。测试覆盖 `auto` 的重载选择、构造器、嵌套泛型，以及超过一个参数存在位字的具名调用。
- **断言**覆盖条件的求值次数与短路、成功时跳过消息、默认条件说明、文本消息的类型检查、格式化和原有函数名。失败用例验证退出状态、包含文件的实际行号、Unicode 和消息中的零字节，原生用例也从保存的带调试位置的 IR 构建。

随机输入在默认配置下可以重复。要换一组输入并复现结果，可以给 `Y_TEST_SEED` 传入整数，例如在 PowerShell 执行下面两行。

```powershell
$env:Y_TEST_SEED = '29012'
python -X utf8 -m unittest -v tests.test_text_boundaries tests.test_numeric_contracts
```

在软件模拟的来宾系统里，可以用 `Y_FFI_TEST_TIMEOUT_SCALE` 和 `Y_COVERAGE_TEST_TIMEOUT_SCALE` 放大动态库与覆盖率测试的等待预算。两者都接收正整数，默认值为 `1`。例如给速度较慢的 ARM64 来宾把时间调到六倍。

```sh
Y_FFI_TEST_TIMEOUT_SCALE=6 Y_COVERAGE_TEST_TIMEOUT_SCALE=6 \
  python -X utf8 -m unittest -v tests.test_vm_foreign tests.test_line_coverage
```

在同样的环境运行 `tests.test_project_tools` 时，可令 `Y_PROJECT_TEST_TIMEOUT_SCALE=4` 延长测试驱动等待 `yc` 退出的上限。清单里的各用例 `timeout` 仍按自身设置执行。

用 `yc test --watch` 修改并重跑项目用例时，编译器实际读到的包含文件也会进入监听范围。项目之外的包含文件，以及带其他扩展名的包含文件，在首次被读到后都会触发重跑。删除文件后重新建立，也能触发新一轮验证。成功运行后，监听范围会随实际读取的外部文件更新。

用例省略 `source` 时使用当前构建配置的 `project.source`。同一个程序的多个用例可以只写各自的参数、输入和期望输出。

```toml
[project]
source = "src/main.y"

[tests.smoke]
stdout = "42\n"
```

项目测试的 `stdout` 和 `stderr` 验证 UTF-8 文本。长文本不匹配时会标出首处差异的行与列，列号按 Unicode 字符计算。输出包含无效 UTF-8 时会报告字节位置。验证任意字节内容可用 `stdout_file` 和 `stderr_file`。

VM 用例在一轮测试内复用同一源码生成的 IR，并保留错误定位和行覆盖率所需的位置。手工导出位置也可以用 `yc example.y --target ir --source-locations -o example.ir`。需要在调试器内查看局部变量时用 `--debug-symbols`。

可以并行核对互不写入同一文件的手册示例。结果仍按手册标记的顺序显示。示例共享手册工作目录，需要先后执行的示例使用默认的串行方式。

```sh
yc doctest "manual book" --jobs 4 --target both --timeout 180
```

Windows 和 Linux 上，测试步骤超时或按 Ctrl+C 时会结束本次启动的子进程。并行测试中尚未开始的用例会取消。Windows 回归还检查子进程继承两路输出、程序忽略大段输入和二进制管道是否保留。

```sh
python -X utf8 -m unittest -v tests.test_windows_test_job
```

## 原生回归

```sh
python -X utf8 -m unittest -v tests.test_native
```

原生测试用同一个 Y 源码检查虚拟机和原生程序的输出，并单独覆盖 C/C++ 的数据布局、类型转换、重载、回调、所有权和跨目标链接。先通过 `yc doctor` 检查宿主机编译器。可用 `Y_CC` 显式选用已安装的工具链。运行头文件自动绑定测试时，可通过 `Y_LIBCLANG` 选择动态库，并通过 `Y_CLANG_RESOURCE_DIR` 指定相应版本的内置头文件。Linux 本地运行、Windows 本地运行和跨链接是三个独立的验证结果。

原生测试默认给每次编译命令 180 秒。运行较慢的虚拟机时可以设置环境变量 `YC_TEST_COMMAND_TIMEOUT`，单位为秒。

在可用的 Windows 桌面上，把 `YC_TEST_GUI` 设为 `1` 可启用窗口和控件用例。Tk 用例把 Python 自带的 Tcl/Tk 运行库放到测试程序的临时目录，按与实际打包程序相同的方式加载。Win32 用例使用系统控件。

Windows 上可用实际 VS Code 检查原生断点、单步和 Y Locals。将 `YC_TEST_VSCODE` 设为 `Code.exe` 的路径，`YC_TEST_CPPTOOLS` 设为已安装的 Microsoft C/C++ 扩展目录，然后运行 `python -X utf8 -m unittest -v tests.test_vscode_native`。测试在独立窗口中构建一个小程序，核对包含文件里的断点位置、单步进入和跳出时的调用栈，以及文本、数组、浮点和布尔局部变量。

在 Windows 上可将 `YC_TEST_VENDOR_DIR` 指向已有的 zlib、SQLite 和 fmt 安装目录。各库需要 `include` 中的头文件、`lib` 中的 MSVC 导入库和 `bin` 中的 DLL，文件基名分别为 `zlib`、`sqlite3` 和 `fmt`。指定 Clang 动态库后，运行 `tests.test_native` 下名称以 `test_upstream_` 开头的用例。它们生成公开绑定，核对版本与校验和、SQL 错误和资源释放，以及 C++ 文本参数和返回值。

[项目的 CI 配置](../.github/workflows/ci.yml)列出发布前的自动检查。可用 `python -X utf8 -m unittest -v 模块.测试类.测试方法` 单独重跑失败用例。
