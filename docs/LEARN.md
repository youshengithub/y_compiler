# 用 Y 看懂编译器

[直接进入编译实验室](https://youshengithub.github.io/y_compiler/learn.html)。40 课各有两种写法，打开页面就能查看预先生成的对照记录。要改程序，点「编辑源码」。第一次编译时，浏览器从同一网站下载约 14 MB 的运行环境和编译器。随后的编译、执行和调试都在本机进行，源码和输入不会发到服务器。

## 打开语法树文件

点页面顶部「语法树文件」，可在网页中打开当前程序的完整报告。试试[表达式树与优先级](https://youshengithub.github.io/y_compiler/learn.html#expression/tree)或[冒泡排序的循环与比较](https://youshengithub.github.io/y_compiler/learn.html#bubble/tree)。报告包含交互树图、缩进文本树、节点 JSON 和实际使用的 grammar.txt。四个视图共用选中节点，支持搜索、全部展开和下载。

点节点会显示对应源码、子节点和中文解读。乘法节点会解释两侧操作数以及为什么先于外层加法结合。变量声明会定位到语法文件的原始行，并高亮实际选择的备选分支。运算符优先级和解析器补出的节点会标明来源。

「下载 HTML」保存与预览完全相同的单文件报告，可以断网打开。文本树、完整 JSON 和 grammar.txt 也能分别下载。报告包含程序源码，分享前请确认内容。

在「自己写代码」里修改源码后点「语法树文件」，会先编译当前草稿，再展示结果，不会执行程序。语法错误会显示已识别的部分，并明确标出树不完整。语义错误仍可查看已经完成的语法树。文件包含的树是语义转换之前的解析记录，不代表类型检查已通过。命令行也支持导出，见[语法树文件说明](PARSE_TREE.md)。

## 课堂目录

点「课程目录」可以按课名、知识点、代码或编号搜索。每课上方的提示指出要观察的地方。先在「想一想」中预测输出，点「核对」，再点源码下方的实验按钮，只改一处。切换前后可以对照指令、执行步数和结果。点「恢复原例」回到起点。

1. **编译入门**　[表达式与优先级](https://youshengithub.github.io/y_compiler/learn.html#expression) · [循环与跳转](https://youshengithub.github.io/y_compiler/learn.html#loop) · [函数与栈帧](https://youshengithub.github.io/y_compiler/learn.html#function) · [输入与字符编码](https://youshengithub.github.io/y_compiler/learn.html#input) · [推导类型与除法](https://youshengithub.github.io/y_compiler/learn.html#division)
2. **判断与循环**　[及格线与分支](https://youshengithub.github.io/y_compiler/learn.html#branch) · [逻辑与的短路求值](https://youshengithub.github.io/y_compiler/learn.html#short_circuit) · [跳过与提前结束](https://youshengithub.github.io/y_compiler/learn.html#skip) · [嵌套循环与计数](https://youshengithub.github.io/y_compiler/learn.html#nested) · [guard 与提前返回](https://youshengithub.github.io/y_compiler/learn.html#guard)
3. **数组与文本**　[数组与逐项遍历](https://youshengithub.github.io/y_compiler/learn.html#array) · [数组切片与共享存储](https://youshengithub.github.io/y_compiler/learn.html#slice) · [二维数组的行列布局](https://youshengithub.github.io/y_compiler/learn.html#matrix) · [文本拼接与顺序](https://youshengithub.github.io/y_compiler/learn.html#join) · [Unicode 与文本切片](https://youshengithub.github.io/y_compiler/learn.html#unicode)
4. **函数与类型**　[引用与独立副本](https://youshengithub.github.io/y_compiler/learn.html#reference) · [同名函数与重载](https://youshengithub.github.io/y_compiler/learn.html#overload) · [泛型函数的实例化](https://youshengithub.github.io/y_compiler/learn.html#generic) · [可变参数与遍历](https://youshengithub.github.io/y_compiler/learn.html#variadic) · [递归与调用深度](https://youshengithub.github.io/y_compiler/learn.html#recursion)
5. **对象与赋值**　[对象状态与方法](https://youshengithub.github.io/y_compiler/learn.html#method) · [数据类与命名复制](https://youshengithub.github.io/y_compiler/learn.html#copy) · [平行赋值与交换](https://youshengithub.github.io/y_compiler/learn.html#swap)
6. **[算法专题](https://youshengithub.github.io/y_compiler/learn.html#algorithms)**　共 12 课，覆盖查找、排序、区间计算、动态规划、数论与图搜索。见下方[算法课的实验步骤](#算法课的实验步骤)。
7. **错误与调试**　[defer 与清理顺序](https://youshengithub.github.io/y_compiler/learn.html#defer) · [try、catch 与错误传播](https://youshengithub.github.io/y_compiler/learn.html#catch) · [定位语法错误](https://youshengithub.github.io/y_compiler/learn.html#syntax) · [只读变量与语义错误](https://youshengithub.github.io/y_compiler/learn.html#readonly) · [数组越界与运行错误](https://youshengithub.github.io/y_compiler/learn.html#bounds)

### 三种讲课方法

- **先猜，再验证。** 打开[短路求值](https://youshengithub.github.io/y_compiler/learn.html#short_circuit)，先找源码里的除法。请学生判断分母为 0 会发生什么。到「中间表示」查看 `DIV` 执行了几次，再把组数改成 3，找到让程序跳过除法的那条指令。
- **跟着值找原因。** 打开[递归](https://youshengithub.github.io/y_compiler/learn.html#recursion)，点「看虚拟机」。依次点击「调用顺序」里的 `n=4`、`n=3`、`n=2`、`n=1`，记录每次的 `EBP` 和参数槽号。点「下一步」看各层如何返回。也可以在第 3 行设断点，点「运行 VM」，反复点「继续」。把参数从 4 改成 5，解释为什么结果从 24 变到 120。
- **判断错误发生在哪一步。** 分发[语法错误](https://youshengithub.github.io/y_compiler/learn.html#syntax/compare)、[语义错误](https://youshengithub.github.io/y_compiler/learn.html#readonly/compare)和[运行错误](https://youshengithub.github.io/y_compiler/learn.html#bounds/compare)这三个链接。让学生分别确认有没有完整的语法树、有没有生成指令、VM 执行到了哪里。先自行修复，再与原例比较。三个对照版特意触发错误，原例都能正常运行。

在网页上切换示例后，可以直接复制地址栏链接。链接中的 `#recursion` 指向原例，`#recursion/compare` 指向对照版。链接只记录课次和版本，学生自己的编辑、断点和标准输入不会包含在内。

## 算法课的实验步骤

点「算法专题」进入独立目录，也可以直接打开下面的任意一课。每课都从第一次关键操作开始。上方的「播放关键步」按算法的动作前进，例如比较相邻元素、写入表格或从队列取出节点。下方的「下一步」只执行一条 VM 指令。两套按钮使用同一份执行记录，随时可以切换。

- **查找与双指针**　[线性查找与哨兵值](https://youshengithub.github.io/y_compiler/learn.html#search) · [二分查找](https://youshengithub.github.io/y_compiler/learn.html#binary) · [双指针求两数之和](https://youshengithub.github.io/y_compiler/learn.html#pairs)
- **排序与归并**　[冒泡排序](https://youshengithub.github.io/y_compiler/learn.html#bubble) · [插入排序](https://youshengithub.github.io/y_compiler/learn.html#insertion) · [有序归并与稳定性](https://youshengithub.github.io/y_compiler/learn.html#merge)
- **区间与动态规划**　[前缀和与区间查询](https://youshengithub.github.io/y_compiler/learn.html#prefix) · [滑动窗口求最大和](https://youshengithub.github.io/y_compiler/learn.html#window) · [动态规划爬台阶](https://youshengithub.github.io/y_compiler/learn.html#stairs)
- **数论与图搜索**　[辗转相除求最大公约数](https://youshengithub.github.io/y_compiler/learn.html#gcd) · [分治与递归快速幂](https://youshengithub.github.io/y_compiler/learn.html#power) · [广度优先搜索 BFS](https://youshengithub.github.io/y_compiler/learn.html#bfs)

紫色格子标出变量当前指向的下标，浅蓝色区域表示还在考察的区间。绿色下划线标记与上个关键步相比发生变化的值。按指令单步时，比较的是前一条指令。数组视图每帧最多显示三个长度不超过 12 的一维整型数组，其他内存仍可通过栈顶预览检查。

1. **预测一次查找。** 在[二分查找](https://youshengithub.github.io/y_compiler/learn.html#binary)中，先记录 `low=0`、`mid=3`、`high=6`。中间值 7 比目标 3 大。请学生画出还可能包含答案的区间，再点右箭头验证。切到[改查 10](https://youshengithub.github.io/y_compiler/learn.html#binary/compare)，依次比较 7、11、9，最后点「看结果」，解释为什么输出 -1。
2. **分清比较与移动。** [冒泡排序](https://youshengithub.github.io/y_compiler/learn.html#bubble)对四个数做六次相邻比较。停在第一次比较，用「下一步」观察临时变量和两次写入。再看[插入排序](https://youshengithub.github.io/y_compiler/learn.html#insertion)，切成有序输入。输出的 0 只统计右移次数，程序仍需比较相邻元素。最后对比归并的两种写法，记录两个 4 的来源次序。
3. **先填表，再写递推式。** 在[爬台阶](https://youshengithub.github.io/y_compiler/learn.html#stairs)里先遮住后面的值，从 1、1 开始预测下一格。每一格按最后一步走一级或两级分类。切换到四级台阶只需算到下标 4，尚未使用的格子不参与结果。
4. **区分队列位置和节点编号。** 在[广度优先搜索](https://youshengithub.github.io/y_compiler/learn.html#bfs)里，`queue[head]` 是本次出队的节点 `u`，`dist[u]` 才是它与起点的距离。队列虚线格子在当前有效区间之外。加入直达边后，再看节点 4 出现在第几层。讨论为何给节点标记距离的时机应在入队时。

时间和额外空间按输入规模增长的最坏情况标注。数组长度通常用 n，归并两段分别用 m、n，图的顶点数用 V，快速幂中的 n 是指数。计数器统计当前输入命中某条关键指令的次数。一次运行无法证明渐近复杂度。前缀和课的时间包含建表，归并空间包含新数组，图搜索使用邻接矩阵，空间栏只计算输入矩阵以外的开销。

想换一组数据时，在课堂页点「编辑源码」，修改数组或目标值，再点「运行 VM」。只要原来的关键语句仍能唯一定位，页面就会按新编译的行号和指令重新定位关键步。修改后的程序不再显示原例的复杂度。如果关键语句也改了，仍可逐行、逐指令调试。

## 先运行自己的程序

打开[自己写代码](https://youshengithub.github.io/y_compiler/learn.html?write=1)，直接在空白的 `main.y` 里输入下面三行。也可以选「输出」「计算」「循环」「函数」，或从「全部课堂示例」选择任意一课，再点「填入空白编辑器」。第 4 课会预填标准输入 `A`，可以换成其他字符。点「编译」，查看语法树和中间表示。此时程序还没有运行。

```y
int c;
c = in();
out(c);
```

展开「标准输入与指令上限」，输入 `梨`。点第 3 行的行号设断点，再点「运行 VM」或按 Ctrl + Enter。程序执行到输出之前会停下。此时变量 `c` 已有值，输出区仍是空的。点「继续」，输出区出现 `梨`。输入框里的换行也会被读取，读完返回 EOF。

- 「调试」会重新编译，从入口文件第一条实际执行的语句开始暂停。「运行 VM」遇到断点也会暂停。空行和注释没有可执行语句。
- 暂停时高亮的是即将执行的指令。「下一步」只执行一条指令，「走一行」执行到入口文件的下一个语句位置，同一行上的多条语句可以分别停下。点击行号可以增删后续断点。
- 拖动时间轴或按「上一步」查看已执行的记录。回看时「下一步」先沿已有记录前进。「继续」始终从实际暂停的位置恢复，已经读过的字符和已经写出的内容都不会重复处理。
- 「停止」会结束当前后台任务，保留页面中的代码。修改源码后请重新编译。语法错误会显示诊断并尽量选中对应源码行。
- 在「自己写代码」里，编译和运行后编辑器仍然打开。可以直接修改并再次按 Ctrl + Enter，macOS 也可以用 Command + Enter。点行号切换断点，点代码查看当前阶段对应的内容。
- 浏览器允许时，编辑器会将源代码暂存在当前标签页的会话存储里。刷新页面或切回课堂示例后再点「自己写代码」，可以恢复草稿。标准输入、运行记录和断点不会写入会话存储。关闭标签页之前请点「下载源码」长期保存。
- 「打开 .y」把单个 UTF-8 源文件读入 `main.y`，不会自动运行，也不会改写磁盘上的原件。编辑器已有内容时可以点「换回上一份」切换回原文。相邻文件不会一并读入。
- 课堂示例页中的「编辑源码」用于临时改动示例，下拉菜单里的「我的程序」仅保存该页面最近一次提交编译的程序。这份临时实验和独立编辑器的草稿分开保存。

网页版运行单个 Y 文件，可以使用随编译器提供的标准库。默认上限为 100000 条指令，可选择 200 到 100000 步的预设，断点之间累计计数。单次编译或继续运行超过 30 秒会停止。编辑器最多 1000 行、32768 个字符，标准输入最多 8192 个字符。VM 支持内存中的输入输出和部分纯计算服务。文件、网络、进程、线程和外部库调用不在网页版的执行范围。原生 C 视图展示真实生成的代码，构建可执行文件仍需本机工具链。

直接双击本地 HTML 时可以查看和回放已有记录。需要离线教室内多人编辑时，可以按[网站部署说明](GITHUB_PAGES.md)在本机或校内静态服务器上提供完整的 `docs/` 目录。

## 第一课，一对括号改变了什么

打开“表达式与优先级”，选中第 5 行。先猜结果，再看右边的图。

```y
#define FACTOR 3
int seed = 2;
auto score = 1 + seed * FACTOR;
outnum(score);
```

1. 点“预处理”。右边的 `FACTOR` 已经被展开成 `3`。点下方的 `seed`，会跳转到识别它的语法节点。
2. 去“语法树”选“精简”。找到 `ADD` 的两个分支。左边是常量 1，右边是 `MUL`，乘法的两个操作数是 `seed` 和 3。切到“完整”可以看到所有中间层。点 `DIM` 查看 `grammar.txt` 中的声明规则，点 `MUL` 查看优先级匹配记录。
3. 在“语义分析”里确认 `score` 推导为 `int`。往下看，`seed` 和 `score` 的槽偏移分别为 0 和 1。
4. 点“中间表示”。`MOV EAX $0` 把当前帧第 0 个槽的值放进累加器。`MUL EAX 3` 得到 6，`ADD EAX 1` 得到 7，最后 `MOV $1 EAX` 把结果写进第 1 个槽。
5. 选中乘法，点“回放这条指令”。先回退一步，再向前走一步，观察 EAX 从 2 变成 6。继续到最后，`OUTNUM $1` 输出 `7`。
6. 点“给加法加括号”，观察相同变量、相同输入下，指令先后顺序和输出发生了什么变化。回到语法树，找到现在位于上层的乘法节点。

“虚拟机”和“原生 C”是从 IR 分出的两条路线。切换到“原生 C”能看到每条指令实际生成的 C 语句。有些空操作或直接落到下一条指令的跳转没有独立语句。点“完整 C 源码”查看运行库引用、入口和跳转标签。要得到可执行文件，在安装了 C 工具链的环境运行 `yc build lesson_expression.y`。

## 第二课，循环为什么多判断了一次

选择“循环与跳转”。中间表示左侧的箭头表示可静态确定的跳转目标。点击 `JPIF`，对照它的当前 PC 和偏移，沿箭头找到循环后的输出指令。回到 `JMP`，看它如何跳回判断条件。

在 VM 回放里点 `LE`，再点下方的“第几次命中”。变量 `i` 依次取 1、2、3、4。前三次条件成立，EFG 是 0，第四次条件不成立，EFG 是 1。下一步的 `JPIF` 便会离开循环。循环体执行了三次，最终输出 `6`。把上限改成 5，先预测跳转次数，再核对输出 `15`。

试试“走一行”。从第 0 步开始，连点四次，观察初始化、第一次判断和第一次累加。点变量 `total`，下方会列出这个槽依次出现的值 `0 → 1 → 3 → 6`。点 `3` 跳回第二次累加，然后回退一步，对比累加器与变量槽。此时加法已算完，结果还没有写回内存。

“走一行”跳过入口文件之外的指令，按同一源码行的连续指令分组，遇到跳转会分段。变量记录只比较所选函数中相同名字、相同实际槽号的可见值。第一次出现也算一次记录，重复写入相同值不会产生新记录。调用同一个函数多次可能复用这个槽。

## 第三课，函数调用怎样返回

选择“函数与栈帧”，打开虚拟机。依次点击 `FRAME`、`PUSH`、`CALL` 和 `RET`。

- `FRAME` 保存调用者的栈顶和基址等状态，并为返回地址留出空间。
- `PUSH 4` 把参数放入栈中。`CALL` 把下一条指令的 PC 存在新基址前一个槽，切换到函数 `twice`。
- 全局变量 `result` 和参数 `n` 都使用偏移 0。观察 EBP，再看变量旁边方括号里的实际槽号，解释为什么两个值互不覆盖。
- `RET` 恢复调用者的基址和栈顶。结果通过 EAX 带回并写入 `result`，最终输出 `8`。切换成参数 7，再看参数槽和值如何变化。

## 用本机编译器生成离线报告

在仓库根目录运行下面的命令。第一条把 40 课及对照版放到一个 HTML 文件里，第二条只编译，第三条运行并录制虚拟机，第四条读取项目配置。

```sh
python main.py learn
python main.py learn examples/lesson_expression.y
python main.py learn examples/lesson_loop.y --run --max-steps 200 -o output/loop.html
python main.py learn --project . --build-profile debug
```

安装带有此功能的编译器后，可将 `python main.py` 换成 `yc`。省略输出路径时，内置课堂写入 `output/learn.html`，单个文件写入 `output/<文件名>.learn.html`。支持 `-I` 和 `--strict-includes`。在配套 VS Code 插件里，打开已保存的 Y 文件，运行 **Y: Open Compiler Lab** 查看编译结果，或用 **Y: Record VM Replay in Compiler Lab** 录制运行过程。

报告记录紧凑 IR。语法树聚焦入口文件，包含文件中的节点保留各自的来源。静态指令可以按入口文件筛选。需要进一步分析导入的模块时，可以用 [yc parse-tree --with-imports](PARSE_TREE.md) 查看每个模块的树。

VM 页在第 0 步显示初始状态，每次前进一条指令，展示执行后的寄存器、当前帧中的变量预览和栈顶最多 1000 个内存单元。布局来自调试符号，槽里出现初始值并不表示对应的源码声明已经执行。每个快照最多列出 24 个变量，程序输出和错误输出合并显示。回退和拖动只读取已有记录。报告包含源码与运行结果，分享前请核对内容。

录制默认上限为 100000 步，可指定 1 到 100000 步。对自己的源文件使用 `--run` 时，遇到输入、宿主调用、外部函数或输出上限会停止，并显示原因。需要交互输入、多线程和外部库时，使用[运行检查器](RUNTIME_INSPECTOR.md)。语法错误、语义错误、运行错误或提前停止会让命令返回 1。若已经获得部分数据，HTML 会保留可查看的阶段和诊断。

只有生成内置课程时，录制器才会使用课程提供的固定输入并允许 VM 在内存里复制数组。最后三课的对照版会校验预期的报错阶段和内容，匹配成功才视为实验完成。其他错误和步数超限仍会报告失败。

网页编辑器在「标准输入与指令上限」中提供 200、1000、5000、10000、50000、100000 步，默认 100000 步。VM 普通回放和算法关键步都支持 0.5×、1×、2×、4×、10×、25×、50×、100×。100× 表示目标播放速度，实际绘制受设备性能影响。播放按经过的时间推进，在浏览器绘制帧中合并中间画面，仍保留全部单步记录供回退和拖动查看。

内存视图最多显示栈顶 1000 个单元，超出的部分不展示。这是显示上限，不会将程序的可用内存缩小为 1000 个单元。录制按变化保存，并每 256 步保存检查点，支持随机跳转和回退。为兼容原有报告格式，每步仍保留 16 槽的旧预览字段。

## 按函数和栈帧查看内存

在 VM 阶段执行一部分指令，右侧「调用栈与内存分块」会按地址从低到高列出实际存在的栈帧。每块显示函数名、调用编号、地址区间和单元数量。「当前」标记实际执行的帧。点其他分块，查看调用者暂停时的变量。区间采用左闭右开形式，例如 [9, 13) 包含 9、10、11、12 四个单元。

同一函数的递归调用各有独立编号。函数返回后，栈帧从当前视图移除。即使后续调用复用了相同地址，也使用新的调用编号。回退或拖动进度可以恢复当时的调用栈。选中帧消失后，界面回到当前执行帧。寄存器始终显示真实执行状态，不随浏览调用者而切换。

变量显示名称、类型、槽地址和类型化的值。点标量可定位内存单元并查看本次调用内的值变化。数组和对象提供可展开的元素、字段预览，展开状态会随单步保留。借用数组会区分参数存放地址与实际数据地址，点元素可定位到保存数据的栈帧。尚未分配的变量会明确标注，不用零值冒充未录制数据。槽位已有数值不代表源码声明已经执行或初始化完成。

「调用信息」单独列出帧前面的七个控制槽，包括调用者栈顶、帧基址、保存的寄存器和返回地址。「整个栈」恢复录制内存窗口的总览。内存仍最多录制、展示栈顶 1000 个单元。选择较早或较大的帧时，窗口外的单元会提示缺失；类型化变量预览独立保存。调用栈最多展示最近 64 层，每帧最多预览 24 个顶层变量、共 64 个变量节点，数组每层最多 12 项，展开最多两层。超出部分会给出提示，程序执行本身不受这些显示上限影响。

栈帧依据 VM 保存的调用者链和调试作用域恢复，直接复用调试器的变量寻址。相同状态只保存一次，实时调试继续执行时只追加新增状态，避免十万步回放重复复制整份调用栈。网页和 yc learn 导出的离线报告使用相同的展示代码。

完整示例见 [stack_frame_inspection.y](../examples/stack_frame_inspection.y)。可以复制到网页编辑器运行，也可导出离线回放。

~~~sh
yc learn examples/stack_frame_inspection.y --run -o output/stack-frames.html
~~~

输出为两行，分别是 90 和 12。先找 sum 的第三层调用，点调用者比较 n 和 local，再观察第二次 sum 调用复用地址后的新编号。在 probe 内展开 input，点 input[1] 可定位全局数组。选择全局帧，可展开 point 的 x、y 字段。
