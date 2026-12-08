# Y 语言开发者手册

[阅读 238 页开发者手册 PDF](Y-Developer-Manual.pdf) · [LaTeX 入口](manual.tex)

手册包含 61 章，覆盖 Y 语言、C/C++ 接入、调试、构建、环境与库锁定，以及应用发布。随书代码在 `examples/`，运行记录在 `observations/`。扩写版补充了代码的执行过程、输出来源、错误处理路径与构建诊断。账单案例使用 std.math 取得整数运算结果，包含上下界及溢出测试。集合实验包含列表推导式、字典遍历、嵌套集合、数据类以及稳定排序。文本、目录和标准库章节覆盖 Unicode、递归文件匹配、SHA-256、JSON 基本值、CSV 自定义分隔符和 URL 表单值。工具链实验补入 VM 调用本地 C 动态库及源码覆盖报告，泛型章节给出带 `auto` 的具名参数和默认表达式用法。 本版补充了普通方法与同名泛型方法的选择规则、逐行读写 API，以及用归档修复锁定库并保留原有文件的流程。

示例以本轮验证的 Y 0.1.309 预览版为准。部分功能依赖更新后的编译器，例如 `try/catch`、`yc check` 和集合的 `len` 与列表遍历。入门示例现用默认的 println。运行新版示例需要当前工作区的编译器，可直接用源码入口执行。

从项目根目录执行 `yc doctest "manual book"`，可核对标记过的示例。用 `--target both --timeout 180` 同时检查虚拟机与原生输出，并给每种运行方式预留 180 秒。用 `--list` 查看可选示例，用 `--match "*json*.y"` 只运行匹配的示例。

在本目录用 XeLaTeX 编译。通常需要两遍来更新目录页码和交叉引用，仍有重新编译提示时再运行一遍。Linux 上需要 Noto CJK 字体，Windows 可使用手册自动检测的系统中文字体。

```text
xelatex -halt-on-error manual.tex
xelatex -halt-on-error manual.tex
```
