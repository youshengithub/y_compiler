# GitHub Pages 网站

项目首页是 [youshengithub.github.io/y_compiler](https://youshengithub.github.io/y_compiler/)。仓库的 Pages 发布源为 **Deploy from a branch → add_struct → /docs**。网页入口是 `docs/index.html`，样式和交互分别在 `docs/style.css` 与 `docs/site.js`。空的 `docs/.nojekyll` 让 GitHub 直接发布静态文件。

## 预览

`docs/learn.html` 同时包含静态课堂记录和浏览器编辑器。修改 `src/`、`lib/`、`browser_lab/`、`docs/lab/worker.mjs` 或课堂示例后，在仓库根目录运行 `python browser_lab/build.py`。请一起提交生成的 `docs/learn.html` 和 `docs/lab/compiler.zip`。本机 `yc learn` 导出的是单文件报告，只支持查看记录，不要用它覆盖网站入口。

网页通过模块 Worker 加载同源的 [Pyodide](https://pyodide.org/en/stable/usage/webworker.html)，将 Y 编译器和标准库解包至浏览器的内存文件系统。每次提交的是源码字符串、输入和断点。暂停时 Worker 保留当前 VM 的执行位置，每次恢复只传回新增的指令记录。点击「停止」会终止 Worker，下次运行重新初始化。运行环境及来源见 [docs/lab/NOTICE.md](lab/NOTICE.md)。

在仓库根目录运行下面的命令，然后访问 `http://127.0.0.1:8000/`。

```sh
python -m http.server 8000 --bind 127.0.0.1 --directory docs
```

访问 [本机编辑器](http://127.0.0.1:8000/learn.html?write=1)，输入 `outnum(6*7);` 并运行，确认输出 42。点「课堂示例」再回到「自己写代码」，检查同一标签页内的草稿恢复。直接双击 HTML 时只展示课堂记录。部署到其他静态服务器时，保留 `lab/` 目录结构，并为 `.mjs` 和 `.wasm` 设置 JavaScript 和 WebAssembly 对应的 MIME 类型。

要增加课堂实验，在 `examples/lesson_<key>.y` 编写原例，在 `src/lessons.py` 登记唯一的替换片段、观察阶段、问题和解答。用 `stdin` 提供固定输入，只有专门讲诊断的对照版才填写 `failure`。把预期输出加入 `tests/test_diagnostics.py` 的课程测试并更新[课堂目录](LEARN.md#课堂目录)。重新构建后执行 `python -m unittest tests.test_diagnostics.CompilerLessonTests tests.test_browser_lab`，再从浏览器实际运行课程，确认 Web Worker 包含所需模块。

算法课还要配置 `Algorithm` 的分类、复杂度、关键动作和定位条件。两种写法都必须有且仅有一行包含 `anchor`，必要时用 `opcode` 选中该行真正执行目标操作的指令。回放从这条指令的实际命中记录生成。测试应同时覆盖关键步次数、数组内容和最终输出。可从 [算法专题](http://127.0.0.1:8000/learn.html#algorithms) 检查目录与播放。

示例源码和 VM 输出都在 `index.html` 中。修改示例时，把对应代码复制到一个 `.y` 文件，用 `yc 文件名.y --target vm` 核对输出，再更新网页。浏览器播放预先记录的输出，并提供复制和下载源文件。

首页的安装命令使用 0.1.310 预览版，开发者手册仍链接到附有 PDF 的 0.1.309 预览版。发布新版本后，核对 `index.html` 里的安装命令、课堂功能提示和下载链接。

课堂和命令行导出的树文件复用 src/parse_tree_html.py 模板与 src/parse_tree_explain.js 的节点解读。修改相关 JS、CSS 或 grammar.txt 后，同样运行 browser_lab/build.py，同步更新页面中的内容安全策略哈希。网页预览使用隔离 iframe，导出的 HTML 包含同一份源码和解析报告。
