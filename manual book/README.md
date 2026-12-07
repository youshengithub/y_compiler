# Y 语言开发者手册

[阅读 208 页扩写版 PDF](Y-Developer-Manual.pdf) · [LaTeX 入口](manual.tex)

手册包含 59 章，覆盖 Y 语言、C/C++ 接入、调试、构建、环境与库锁定，以及应用发布。随书代码在 `examples/`，运行记录在 `observations/`。扩写版补充了代码的执行过程、输出来源、错误处理路径与构建诊断。账单案例另有整数合计的上下界及溢出测试。

示例以本轮验证的 Y 0.1.309 预览版为准。部分功能依赖更新后的编译器，例如 `try/catch` 和 `yc check`。

在本目录用 XeLaTeX 编译。通常需要两遍来更新目录页码和交叉引用，仍有重新编译提示时再运行一遍。Linux 上需要 Noto CJK 字体，Windows 可使用手册自动检测的系统中文字体。

```text
xelatex -halt-on-error manual.tex
xelatex -halt-on-error manual.tex
```
