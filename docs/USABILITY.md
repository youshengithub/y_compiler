# Y 易用性更新

可以先运行 `yc run --vm examples/usability.y`。同一个示例也可以用 `yc run --native examples/usability.y` 构建运行。

## 局部变量与函数

```y
let name="Lin";
let limit=40;
auto a=3;
auto b=9;
a,b=b,a;
```

`let` 从初始值推断类型，普通字符串字面量推断为 `text`。它只初始化一次，之后也不能通过可写引用、数组元素或可变方法修改。需要修改时使用 `auto` 或显式类型。平行赋值先从左到右计算所有右侧表达式，各计算一次，再写入已声明的变量。目标必须是互不相同的变量名，值必须与目标类型匹配。

```y
int total(int initial, int... extra) {
    for(auto value in extra) { initial+=value; }
    return initial;
}

auto values=[2,3,4];
println(total(1,2,3,4));
println(total(1,...values));
println(total(1));
```

三行输出依次为 `10`、`10`、`1`。可变参数必须放在最后，函数内读到的是只读切片。已有的数组或切片可以直接展开，展开项独占可变部分。可变参数调用使用位置参数。泛型函数的空可变参数调用使用显式类型，例如 `sum<int>()`。同名固定参数重载优先匹配。

```y
must_use int read_count() { return 5; }
discard read_count();

int cap(int candidate) {
    guard(candidate>=0) else { return 0; }
    guard let value=option::some(candidate) else { return 0; }
    return value;
}
```

直接丢弃 `Result`、`Status` 或 `must_use` 函数的返回值会产生警告。使用 `?` 传播错误，使用 `is_ok()` 就地检查，或用 `discard` 表明此处确实要丢弃。获得文件、缓冲区等拥有资源的返回值时，应使用 `using auto` 接管资源。带 JSON 诊断的编译也会报告对应的警告位置。

`guard` 的失败分支在每条路径上都要通过 `return`、`break` 或 `continue` 离开当前执行路径。`guard let` 对 Option 求值一次，成功后在当前作用域内引入只读变量。

```y
data class User { text name; int score; };
auto original=User("Lin",8);
auto updated=original.copy(score=10);
println(original);
println(updated);
```

`copy()` 和带命名参数的 `copy(score=10)` 都返回同型的新值。未指定的字段从原值读取。文本字段仍遵循 `text` 的借用规则，编译器会检查副本是否超出文本所有者的生命周期。

## 从数组取得分块和滑窗

```y
auto values=[1,2,3,4,5];
for(auto index,auto part in values.chunks(2)) {
    println(f"{index}: {len(part)}");
}
for(auto part in windows(values,3)) {
    println(part[0]);
}
```

分块的长度依次是 `2, 2, 1`，滑窗打印 `1, 2, 3`。两者接受一维数组或切片，循环变量是指向原数据的视图。原数组可写时，写入分块元素会更新原数组。滑窗每次前进一个元素，只产生完整窗口。可以使用函数形式 `chunks(source,width)` 或方法形式 `source.chunks(width)`。字面量宽度必须大于零，运行时算出的非正宽度产生空循环。

## 模块、资源和 API 文档

```y
// helpers.y
/// Double the input.
export int double_value(int input) { return input*2; }
```

```y
// facade.y
import helpers as impl;
export use impl::double_value as twice;
```

```y
// main.y
import facade as api;
use extension api::twice as doubled;
int number=21;
println(number.doubled());
```

在 `yproject.toml` 的 `[modules]` 中声明两个模块。转导出引用上游的公开声明，支持改名和多层转导出，也保留原函数的重载。扩展方法须由调用文件明确引入，导出函数的第一个形参是接收者。同名的原有方法优先。

`#embed ICON "assets/icon.bin"` 将构建时文件变成只读字节切片，`#embed_text HELP "assets/help.txt"` 将 UTF-8 文件变成 `text`。相对路径从声明文件所在目录解析，资源必须位于该目录内，单个文件上限为 1 MiB。构建产物包含数据，运行时无需附带原文件。

在工程目录执行 `yc doc --project . -o output/api/index.html`，可得到能离线搜索的 HTML。公开声明前紧邻的 `///` 注释与围栏代码会一起呈现。项目模块只展示公开 API，独立文件没有显式导出时展示顶层声明。

## 数值、字节与时间

- `std.random` 的 `Random(seed)` 可重复生成整数，`below` 使用拒绝采样，`choice`、`shuffle` 和 `sample_into` 接受已有切片。`sample_into` 需要独立的目的切片，按原数组顺序写入采样结果。
- `std.decimal` 的 `parse("2.55",2)?` 按给定小数位数精确解析。`quantize(1)?` 得 `2.6`。舍入参数 `0` 为最接近且正中取偶，`1` 向下，`2` 向上，`3` 向零。系数为检查溢出的有符号 64 位整数，小数位数为 0 到 18。加减乘除在需要时扩展中间计算，舍入之后再检查结果能否存入 64 位系数。除零返回错误。用 `using auto rendered=value.format()?;` 获取可打印的文本。
- `std.bigint` 用 `using auto left=bigint::parse("10000000000000000000")?;` 创建动态整数。`left.add(right.view())`、`subtract`、`multiply`、`divide` 和 `remainder` 都返回新资源，配合 `using auto` 使用。除法向零截断，余数与被除数同号。`from_int` 和 `to_int` 在大整数与有符号 64 位整数之间转换，越界时返回错误。已经初始化的大整数成功更新后，已有视图继续从同一缓冲区读出新值。
- `std.binary` 的 `pack("<Bhq",[255,-8,1000])` 生成字节缓冲区。`unpack("<Bhq",buffer.view())` 返回整数列表。`<`、`>` 分别指定小端、大端。`b/B`、`h/H`、`i/I` 分别表示带符号或无符号的 8、16、32 位字段，`q` 表示有符号 64 位字段。字段可用十进制次数重复，例如 `">2H 3x q"` 中含两个无符号 16 位值、三个填充字节和一个有符号 64 位值。写入时填充为零，读取时跳过。字段之间可以加空白，次数与字段之间要连写。只有填充或零次字段时，可省略数值参数。格式、字节长度和整数值域均会检查。
- `std.zoneinfo` 的 `at("America/New_York",unix_millis)` 返回本地日期时间、UTC 偏移秒数和 DST 标记。随库分发的表来自 IANA 2026f，覆盖 UTC 1900 至 2100 年。用 `scripts/update_zoneinfo.py` 可从新版本 `tzdata` 重新生成。

## 子进程、HTTP 和后台任务

`std.process` 接收参数数组。`process::run(argv,timeout_ms=5000,capture_limit=4096)?` 分别捕获标准输出和标准错误。空格和引号作为参数内容原样传递，程序直接启动。`status()` 是子进程的退出状态，`timed_out()` 和两个截断标记用于处理超时或较长输出。`stdout()?` 和 `stderr()?` 返回借用字节切片。超时终止直接子进程。复用 `Completed` 时，新进程启动失败会保留上次成功的捕获结果。

`std.http` 有 `get(url,headers,timeout_ms)` 和 `post(url,body,headers,timeout_ms)`。用换行分隔请求头，由客户端处理连接和消息体长度。`status()` 可读取包括 4xx 在内的服务器状态。`header(name)?` 返回可选的响应头文本。`read(destination.view())?` 每次填入调用方的字节缓冲区，返回 0 表示响应结束。服务器声明的响应体提前断开时，读取返回错误。使用 `using auto` 管理响应。HTTPS 使用后端的证书验证。VM 走 Python 标准库，Windows 原生走 WinHTTP，Linux 原生构建 HTTP 程序需要 libcurl 7.66 或更高版本的开发包。

`std.task` 提供 `task::open<T>(capacity)?` 和 `TaskGroup()`。通道的消息复制整数、实数、布尔值和由这类值构成的普通记录。容量同时受消息个数和底层 256 个单元的限制。`receive(timeout_ms)?` 返回 Option，封口后读尽返回 None，超时返回错误。`using auto group=task::TaskGroup();` 保证离开作用域时等待任务。工作函数接收取消令牌，定期调用 `task::cancelled(token)`，才能响应 `group.cancel()`。显式 `group.wait()?` 会报告工作任务失败。
