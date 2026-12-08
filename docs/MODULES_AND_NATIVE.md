# 模块、原生绑定与构建的实现设计

本文细化 [Y 的语言与开发体验设计](DESIGN.md) 中的实现边界。新增的模块、错误和交付约定按下面的顺序接入现有编译器。

## 模块解析与编译

项目清单定义入口文件、直接依赖和本项目可导入的模块。库清单的 `[modules]` 定义公开的模块名与源码路径。标准库模块由当前编译器提供，随项目锁定的编译器版本变化。

每个模块用包身份和模块名识别。同一个包通过两条依赖路径被引用时，共用一个模块实例。锁文件为库包和原生产物提供唯一身份。显示给用户的名字是声明的模块名和导入别名，编译器内部则使用规范的模块身份解析同名符号。

普通的 `import sqlite;` 查找唯一匹配的公开模块。两份依赖公开同名模块时，用户可以写 `import "sqlite-compat"::sqlite as sqlite;` 指定包。引号里的名称匹配依赖清单中的包身份，后面的名称匹配该包公开的模块。标准库模块使用 `std` 前缀。

1. 项目加载器读取清单和锁文件，取得每个包的公开模块映射。导入只从当前模块所属项目的可见依赖中查找。
2. 前端按文件单独预处理并生成语法树。沿用原有源码位置，为导入语句、导出声明和调用记录来源。
3. 从入口建立模块图。按依赖顺序收集公开类型、函数签名和常量。字段与方法遵守类型本身的访问权限。
4. 用收集到的类型检查函数体和解析 `auto`。导入别名依次用于类型名、函数名和静态成员名。前端随后将模块汇总到现有 IR，保持位置映射和全局符号唯一性。
5. 编辑器读取同样的模块关系和公开接口。未保存的改动可作为内存源码传给前端，依赖中的已保存文件按缓存复用。

同一次编译可以包含新模块和旧源码。旧源码以 `#include` 的方式参与调用它的模块。宏展开、文件包含和作用域仍归当前模块管理。第一版在遇到模块循环时报出形成循环的导入语句，以及从入口到该依赖的路径。

具体接入时，将编译器的语法解析与类型检查分别调用。模块解析产生自己的语法树和位置映射。进入现有 IR 生成阶段时，为各模块分配互不重叠的内部位置区间。这样可以继续使用现有以整数偏移记录的诊断和调试信息，再通过模块的映射找到实际文件和行列。

解析阶段标记出可以按模块查找的语法操作数。导入图组好后，在搬移源码位置时一起改写这些名称。字面量、原生符号和宏展开的源码位置仍由各自的规则处理。同一进程可以复用预处理文本和语法相同的模块树，别名和绝对源码位置由每次构建重新确定。编辑器会复用近期解析过的依赖。

导入别名在符号解析时转换到模块身份。变量、类型、函数和成员的引用都解析到实际声明。`extern cpp` 后面的原生命名空间保留给原生编译器。库中未导出的声明由库自身解析，应用只通过库接口访问公开名称。

每个模块有自己的文件作用域，模块内的 `extern` 沿用文件级声明机制。链接时给 Y 侧的函数和类型绑定模块身份，生成的原生调用仍引用原来的 C/C++ 符号。几个模块各自包含同名的私有辅助函数时，链接使用各自的模块身份区分它们。

### 增量处理

每个模块分别保存源码摘要和公开接口摘要。源码摘要用于复用解析结果，接口摘要用于判断哪些导入者需要重做类型检查。需要在调用方实例化的泛型函数体和默认实参参与接口摘要。构建缓存额外记录目标 ABI、编译器和参与原生编译的头文件。应用变更普通函数体时，前端可以复用其他未变化模块的类型结果，第一版仍重新汇总应用的 IR。

编辑器在导入补全时读取模块名索引，在成员补全时读取已经解析的公开接口。项目文件或依赖锁更新时重算模块关系，普通源码编辑只使受影响的模块失效。后台分析可以取消旧版本的请求，当前编辑内容借用未变化的依赖结果。

## 资源和错误的编译规则

包内的原生绑定区分普通值、借用地址和拥有释放义务的资源。公开对象若包含拥有的资源，整个对象遵循同一套转移规则。现有的普通对象继续按值复制。

在函数体内记录拥有资源的变量是否初始化、是否已经转移，以及需要在哪个作用域清理。每条 `return`、`?`、`break`、`continue` 或跳转离开作用域的路径都通过相应的清理步骤。通过判断语句汇合时，编译器根据进入该点的各条路径判断资源是否还可用。条件创建的资源只在实际创建成功后加入清理。跳转进入需要初始化资源的作用域时，在跳转处报错。

自动释放和已有的 `defer` 按各自加入作用域的逆序执行。移入返回值或其他所有者时，原位置交出释放责任。把资源借给函数时，所有权仍在原处。第一版的借用参数仅能在被调用函数执行期间使用，允许返回或保存的长期借用留给能够完整声明归属的接口。

`return move(resource)` 直接移交当前函数里一个 `using` 绑定。编译器将返回路径上的清理动作与具体绑定关联，跳过移交对象的关闭动作，执行其余动作后再复制对象到调用方的返回位置。返回类型为 `Result<T>` 时生成成功值并把对象放在负载字段。借用的源对象在调用方重新获得生命周期。

`db.scalar<int>(sql)?` 可降级为一次函数调用和一个条件分支。

1. 调用返回 `Result<int>` 到临时位置。
2. 成功分支把整数交给后续表达式。
3. 失败分支把该错误移入调用方的返回位置，执行退出路径的清理，然后返回。

包绑定声明 `sqlite3_open` 的状态码与输出资源之间的关系。若打开失败但原生库已经创建连接，绑定先取得错误详情，再释放连接。连接成功交给应用后，释放义务随对象转移。C++ 异常由绑定代码捕获，包可以把它映射到同样的错误接口。

错误值带来源模块、原生状态码和消息。成功结果按值返回。连接、文件或缓冲区的生命周期由结果中的拥有值管理。处理一次失败时记录错误经过的调用点，编辑器可将这些位置直接关联到源码。

### 应用入口

项目可以在 `[project]` 中声明 `entry = "main"`。入口通常采用 `int main()`，函数体和普通 Y 函数遵循同样的类型规则。编译器先初始化全局声明，再调用入口，并将返回值转成退出状态。`void main()` 正常完成时退出状态为零。带入口的源文件由声明组成，应用逻辑写在入口或它调用的函数里。

项目入口约定用于清单声明的源文件。测试指定自己的源文件时，可自行定义顶层脚本。`Result<int> main()` 在同一位置接入错误输出，资源清理仍由函数退出路径处理。

## 原生调用怎么生成

头文件生成器读取可见的符号和准确类型。对明确的标量、枚举、固定布局值和简单的 C 函数，可以直接生成声明和参数转换。指针关联的长度、输出缓冲区是否可写、资源由谁释放、原生库能否保留参数地址等约定由包作者声明。库升级时在同一份配置下重新生成绑定。

包作者可以把现有生成命令的参数写入项目清单。下面的配置表达 SQLite 的机械转换。Y 模块里的普通函数负责把状态码、资源和错误消息组合成公开的 `Result` 接口。

```toml
[bindings.sqlite]
header = "vendor/include/sqlite3.h"
include_as = "<sqlite3.h>"
language = "c"
symbols = ["sqlite3_open", "sqlite3_close", "sqlite3_errmsg"]
c_strings = ["sqlite3_open:1"]
pointer_args = ["sqlite3_open:2=out"]
text_outputs = ["sqlite3_errmsg"]
output = "lib/internal/sqlite_binding.y"
```

库维护者运行 `yc bind-header --project . --binding sqlite` 重新生成这份内部绑定。`header` 提供解析输入，`include_as` 指定生成的绑定所引用的头文件。Windows 的目标配置可把随包头文件加入搜索路径，Linux 的配置可使用系统库的搜索路径。应用构建时使用包中已有的绑定结果。

标量和常见文本签名可以直接生成公开 Y 函数。下面的头文件声明 `std::string note_format::count(long long)`，绑定把返回值校验为 UTF-8，再封装成 `Result<OwnedText>`。

```toml
[modules]
fmt = "lib/format.y"

[bindings.format]
header = "include/format_notes.hpp"
language = "cpp"
symbols = ["note_format::count"]
owned_text_results = ["note_format::count"]
exports = { "note_format::count" = "count" }
output = "lib/format.y"
```

应用调用 `using auto caption = fmt::count(total)?;`，再把 `caption.view()` 传给输出函数。编辑器从依赖公开的类型中找到 `view()`，可以跳到它的定义。需要手动声明资源、指针和返回码之间关系的接口可在已有绑定上封装普通的 Y 函数。

返回整数或枚举状态码的 C 接口可以公开为 `Status`。如果有一个用 `out` 声明的标量指针，生成器把它收进 `Result<int>`、`Result<bool>` 或 `Result<real>`。例如 `int probe(int channel, double *value)` 可以这样绑定。

```toml
[bindings.sensor]
header = "sensor.h"
exports = { probe = "read" }
pointer_args = ["probe:2=out"]
status_results = ["probe"]
output = "sensor.y"
```

应用可以写 `auto temperature = sensor::read(channel=2)?;`。公开函数保留头文件中可用的参数名，调用位置参数仍然有效。无名参数或无法用在 Y 中的名称由生成器补齐。默认成功码是 `0`，`status_results = ["probe=1"]` 可以指定其他成功码。失败保留原生状态码，输出值只会在成功时返回。命令行使用 `--status-result probe` 或 `--status-result probe=1`。

公开绑定也可以生成带 `close()` 的 C 资源类。例如下面的配方把 SQLite 连接交给 Y 的 `using` 管理。

```toml
[bindings.sqlite_connection]
header = "vendor/include/sqlite3.h"
include_as = "<sqlite3.h>"
exports = { sqlite3_open = "open" }
c_strings = ["sqlite3_open:1"]
output = "lib/sqlite_connection.y"

[bindings.sqlite_connection.resources.Connection]
acquire = "sqlite3_open"
output = 2
release = "sqlite3_close_v2"
release_status = true
release_on_error = true
methods = { sqlite3_errcode = "error_code", sqlite3_changes = "changes" }
```

调用方可以写 `using auto db = sqlite::open(u8"笔记.db")?;` 和 `auto changed = db.changes()?;`。退出作用域时自动关闭连接。资源关闭后，已有的普通别名也会收到关闭错误。方法从第一个原生参数接收连接，其他参数继续使用标量、文本和字节切片的绑定规则。状态码仍可通过 `status_results` 配置。

省略 `output` 时，获取函数直接返回指针。`release` 默认要求返回 `void`。选用 `release_status = true` 时，释放函数返回 `int`，配方作者须选用调用后会消耗句柄的函数。`release_on_error = true` 表示获取失败时写出的非空指针也归调用方释放。生成的资源在创建它的 Y 线程内使用。

如果一个资源由另一个资源创建，可以用 `receiver` 和 `method` 把获取函数公开为父资源的方法。下面的配置接在上面的连接配方中。`argument_values` 按头文件中的参数编号固定值，`discard_outputs` 接收并丢弃辅助输出。

```toml
# 加到 [bindings.sqlite_connection]
# c_strings 也加入 "sqlite3_prepare_v2:2"
argument_values = ["sqlite3_prepare_v2:3=-1"]
discard_outputs = ["sqlite3_prepare_v2:5"]

[bindings.sqlite_connection.resources.Statement]
receiver = "Connection"
method = "prepare"
acquire = "sqlite3_prepare_v2"
output = 4
release = "sqlite3_finalize"
release_status = true
methods = { sqlite3_step = "step", sqlite3_column_int64 = "integer" }
```

应用用 `using auto statement = db.prepare(u8"SELECT COUNT(*) FROM notes")?;` 获取语句。父资源关闭后会拒绝新的调用，现有子资源可以继续使用，原生父句柄会在最后一个子资源释放后才关闭。普通公开函数也支持固定值和丢弃输出，命令行参数分别为 `--argument-value` 和 `--discard-output`。

公开绑定会用 `Option<T>` 接收和返回普通 C++ 可选值，用 `Result<T>` 接收和返回 `std::expected<T, E>`。错误类型可以是整数或枚举，`std::expected<void, E>` 对应 `Status`。这两类容器可以嵌套。接收 `std::optional<std::string_view>` 的函数在 Y 中接收 `Option<text>`，比如 `labels::check(options::some(u8"笔记"))`。按值或常量引用接收的 `std::string` 也可使用该接口。

返回的原生文本由 Y 校验和管理。返回 `std::expected<std::string, E>` 的函数公开 `Result<OwnedText>`。返回 `std::optional<std::string_view>` 的函数公开 `Result<OptionalText>`，用 `?` 处理 UTF-8 校验或分配错误，用 `is_some()` 区分缺值和空字符串。原生返回值同时包含一层 `optional` 和一层 `expected` 时，Y 的 `Result<OptionalText>` 表示成功有值、成功无值、失败三种状态。

```y
using auto caption = labels::find(id)?;
out(caption.value_or(u8"未命名"));
```

编译器先依据 Y 公开签名检查调用，再生成原生调用代码。Y 参数值在调用前求值一次。绑定根据原生目标的类型范围检查整数大小，根据字符串编码处理临时存储，并通过准确签名选择 C++ 重载。返回借用文本时，在原生对象失效前复制成 Y 值。

包内可同时保留原生原型和简洁的 Y 接口。例如 zlib 的底层签名包含指针和长度，公开函数接收字节切片。包作者可以用生成配置声明参数关系。遇到需要调用多个原生函数的接口，公开普通 Y 函数或对象方法，用它组织原生调用并处理清理。

### 字节缓冲区与文本表示

`std.bytes::allocate(n)` 返回长度为 `n`、初始填零的拥有缓冲区。它的数据按字节存储，应用可以用 `using auto` 负责释放。缓冲区的 `view()` 和片段的 `slice(start, count)` 只携带同一份数据的范围。`Span.get()`、`set()`、`crc32()` 检查范围和有效期，失效的片段返回 `Result` 错误。文件的 `read(span)` 直接向这段存储写入，返回实际读取的长度。`Span.read_into(output,start=0)` 将指定范围的字节读入一个整数数组或切片，整个目标范围必须可读。`Buffer.append(values)` 批量追加 0 至 255 的整数，参数无效时保留原内容。

`std.encoding` 的 Base64 采用标准字母表，要求合法的末尾填充并检查填充位。十六进制接受大小写，输出默认小写，可指定 `uppercase=true`。URL 编码只保留非保留 ASCII 字符，其他字符按 UTF-8 转义。解码把原始 `+` 保持为加号，并校验解码结果的 UTF-8。旧版 Base64、十六进制和 URL 接口使用携带长度的切片。过去传入 `&items[1]` 的调用可以改用 `items[1:]` 或 `slice(items,1,count)`。[Base64 原文](https://www.rfc-editor.org/rfc/rfc4648.html) [URL 原文](https://www.rfc-editor.org/rfc/rfc3986.html)

编码表单值时，`encoding::url_quote_plus("a b+c")?` 生成 `a+b%2Bc`。用 `encoding::url_unquote_plus(encoded)?` 还原时，裸 `+` 转成空格，`%2B` 还原为加号。无效的百分号转义和无效的 UTF-8 通过 `Result` 返回错误。

`auto magic = b"Y\\0\\xFF";` 推导为只读 `Span`。可直接写 ASCII 和 `\\xNN` 字节转义，零字节计入长度。字面量存放于程序常量区，切片、文件写入和只读原生调用共用这份存储。文件读取和可写的原生参数会拒绝只读片段。用 `using auto buffer = bytes::copy(magic)?;` 可取得独立的可写缓冲区。`source.copy_to(destination)?;` 把完整片段复制到已有缓冲区，支持重叠范围。

`std.fs::open(path)` 接收 UTF-8 字面量、动态文本视图或已有的整数切片。Linux 直接使用 UTF-8 文本字节，Windows 用同一份数据转换成 UTF-16 路径。路径中含零码点或视图已失效时返回错误。

`fs::create(path)` 创建新文件，已有同名文件时返回错误。`fs::open_write(path)` 按调用者的要求覆盖文件。`writer.write(value)` 接受 `text` 和字节片段，两者都按显式长度写入。退出 `using` 作用域会关闭文件。`finish()?` 可以显式关闭并处理关闭时的写入错误。

```y
using auto notes = fs::read_text(u8"笔记.txt")?;
fs::write_text(u8"副本.txt", notes.view())?;
```

`fs::read_text(path)` 校验 UTF-8 并返回有归属的文本。`fs::read_bytes(path)` 返回拥有缓冲区。两者默认最多读取 16 MiB，可以传入第二个参数修改上限。`reader.read_all(maximum)` 从当前位置开始读取，超过上限时保留上限之后的第一个字节，供同一读取器继续读取。`strings::from_utf8(span)` 可以单独解码字节片段。`fs::write_text` 和 `fs::write_bytes` 在同一目录写完临时文件后再发布，写入或替换失败时保留现有目标。

路径对象可直接调用 `path.read_bytes(maximum=4096)?`、`path.write_bytes(span)?` 和 `path.append_bytes(span)?`。字节方法保持原始数据，包括内嵌的零和无法解码为 UTF-8 的字节。用 `using` 持有读取返回的缓冲区。

`fs::read_lines(path)?` 和 `path.read_lines()?` 把 UTF-8 文件读成有归属的文本列表。它们按 `splitlines` 的 Unicode 规则分行，默认去掉每行的换行，`keepends=true` 会保留原有换行。用 `maximum` 指定整个输入的字节上限，默认 16 MiB。返回列表可在路径对象关闭后继续使用。

`fs::write_lines(path, rows)?` 和 `path.write_lines(rows)?` 接受文本数组或切片。每个元素后默认写一个 LF，可以用 `ending="\r\n"` 写入 CRLF，或用 `ending=""` 拼接各元素的原文。空数组写成空文件，输出准备完成后原子替换目标。

```y
result::Status main() {
    using auto file=fs::path("便签.txt")?;
    file.write_lines(["待办", "收集资料"])?;
    using auto lines=file.read_lines()?;
    for(auto line in lines) { println(line); }
    return result::success();
}
```

```text
待办
收集资料
```

用 `keepends=true` 读出的列表可以通过 `lines.join()?` 还原原文，再交给 `write_text` 写入。

`reader.position()?` 返回当前字节偏移。`reader.seek(0)?` 回到开头，`reader.seek(-4, origin=2)?` 移到文件结束前四个字节。参数 `origin` 取 `0`、`1`、`2` 时，基准分别是文件开头、当前位置和文件末尾。

`fs::append_text(path, "下一行\n")?` 和 `fs::append_bytes(path, buffer.view())?` 会在文件末尾写入，文件缺失时自动创建。需要连续追加时用 `using auto file=fs::open_append(path)?;`，再调用 `file.write(...)` 和 `file.finish()`。路径对象也可直接调用 `path.append_text(value)?`。

同一个文件可以由多个进程追加。每次底层写入使用系统当时的文件末尾。需要在多次调用间保留固定顺序时，由调用方协调写入顺序。

`fs::replace(source, target)?` 把已有路径移到目标位置，并按当前文件系统的规则替换目标。它使用系统的重命名操作，同一文件系统内替换成功时，读者看到完整的旧文件或新文件。使用 `using auto moved=source.replace(target)?;` 可以直接取得目标的路径对象，原来的 `source` 仍记录旧路径。跨文件系统移动会返回错误。

`fs::unlink(path)?` 和 `path.unlink()?` 删除文件项。文件已消失时返回 `-2`，可用 `missing_ok=true` 接受这一情况。目录、无效路径和权限错误继续通过 `Result` 报告。普通文件的符号链接删除后，被指向的文件仍可访问。Windows 目录链接沿用文件删除操作的限制。

`using auto here=fs::cwd()?;` 取得进程当前工作目录。返回的是带完整 Unicode 路径的 `Path`，可调用 `here.view()` 查看路径，或用 `here.join(name)?` 得到其中某个文件的路径。工作目录由启动程序时的位置决定。系统读不到工作目录或路径含无法解码的字节时返回错误。

用 `strings::parse_int(text)?` 读取十进制整数。可指定 2 到 36 的进制，或用 `base=0` 识别 `0b`、`0o`、`0x` 前缀，无前缀时按十进制。输入可带正负号、两端的 Unicode 空白与数字间的下划线，数字字符采用 Y 字面量使用的 ASCII 字符。语法错误、超出有符号 64 位范围、无效进制分别返回 `-1`、`-2`、`-3`。

用 `strings::parse_real("  -1_024.5e-1  ")?` 可得到 `-102.45`。它直接接收 `text`，允许两端的 Unicode 空白、ASCII 数字、正负号、小数点、十进制指数和数字之间的下划线。整个输入必须是一个有限的十进制数。无效输入和上溢经 `Result<real>` 返回错误码 `-1`。极小的数按照 `real` 舍入，可得到带符号的零。

用 `auto rng=random::Random64(seed);` 建立可复现的 64 位生成器。`rng.randint(first, last)?` 的区间包含两端，支持有符号 64 位整数的完整范围。`rng.below(upper)?` 返回从零开始且小于上限的整数，`rng.unit()` 返回从零到小于一的浮点数。生成器使用 SplitMix64，给定同样的种子和调用顺序时，VM 与原生程序产生相同的结果。[SplitMix64 参考实现](https://prng.di.unimi.it/splitmix64.c)

用 `json::validate(document)?` 检查完整 JSON 文本，用 `json::validate_file(path)?` 流式检查 UTF-8 文件。返回的 `Validation` 带有 `valid`、从零起算的 Unicode 错误位置 `error_index` 和文件解码状态 `input_error`。校验成功时位置为 `-1`，文件解码正常时状态为 `0`。非法 UTF-8 和读取失败分别用 `-2` 和 `-3` 报告。无法打开文件或内存文档超过 4096 个码点时，通过 `Result` 返回错误。

文件接口接受文件开头的一个 UTF-8 BOM。`error_index` 仍以原文件的码点为准，计入该标记。JSON 字符串里的 `U+FEFF` 会原样保留。[RFC 8259 §8.1](https://www.rfc-editor.org/rfc/rfc8259.html#section-8.1)

用 `using auto document=json::parse(text)?;` 或 `json::parse_file(path)?` 取得 JSON 文档。`document.root()?` 得到根值，`value.get("name")?` 按键取值，`value.at(-1)?` 取得数组或对象最后一个成员。对象按原顺序保留成员，同名键由 `get` 选择最后一次出现的值。用 `as_text()`、`as_int()`、`as_real()` 和 `as_bool()` 取带类型的结果。`number_text()` 保留数值的原始写法，适合读取超过机器整数范围的数值。`as_text()` 返回自有文本，值本身借用文档。

`json::stringify(value)?` 和 `json::write_file(path, value)?` 接受已解析的值与 `text`、`bool`、`int`、`real`，也接受上述四种基本类型的一维数组或切片。已解析的值保留对象成员顺序和数字原文。直接传入 `real` 时保留负零，`NaN` 和无穷大通过 `Result` 返回错误。文件使用 UTF-8，写完后原子替换目标。

```y
using auto encoded=json::stringify(-0.0)?;
println(encoded.view());  // -0.0
json::write_file("enabled.json", true)?;  // 文件内容为 true
using auto names=json::stringify([u8"梨", u8"苹果"])?;
println(names.view());  // ["梨","苹果"]
```

`using auto value=json::unquote("\"山梨\\u00b7果园\"")?;` 把单个 JSON 字符串解码为自有文本。`json::write_string_file(path, value.view())?` 会转义控制字符并原子写入 UTF-8 文件。需要逐个读取键和数组元素时，可以使用 `JsonReader`。它最多接受 64 层嵌套，每个键、字符串或数字最多 4096 个码点。`JsonWriter` 的 `key(text)`、`write_string(text)` 和两个类的 `open_file(text)` 可直接接收 Y 文本。完整用法见 [JSON 文本示例](../examples/json_text.y)。

用 `using auto reader=csv::open(path)?;` 打开 UTF-8 CSV。`using auto row=reader.read_row()?;` 读取一整行，`row.is_some()` 为假表示文件结束。用 `row.size()` 取得列数，再用 `using auto cell=row.get(0)?;` 读取第一列。每行和每个取出的单元格都能独立保存。读取器默认跳过开头的 UTF-8 BOM，可传 `bom=false` 保留它。参见 [CSV 逐行读取示例](../examples/csv_rows.y)。

`using auto writer=csv::create(path)?;` 打开写入器。`writer.write_row(fields)?` 接收文本数组或切片，先检查整行的字段长度，再写入内容。单字段上限为 1024 个 UTF-8 字节。`writer.finish()?` 写完后原子替换目标，`bom=true` 会在文件开头写入 UTF-8 BOM。

CSV 默认用逗号分隔字段。读写都支持指定一个 ASCII 分隔符，例如 `csv::open(path, delimiter=";")?` 读取分号分隔的表格，`csv::create(path, delimiter="\t")?` 写入制表符分隔的文件。用引号、回车、换行或 NUL 作分隔符时，函数会返回参数错误。

用 `using auto fields = strings::split(value, separator=",")?;` 按需拆分文本。每次 `fields.next()?` 取得一个字段，`fields.value()?` 从迭代器借用该字段，到下一次推进或关闭前有效。分隔符可含多个字符，连续分隔符和最后一个分隔符后的空字段都会保留。源文本与分隔符必须活到遍历结束。

`using auto joined=text::join(", ", ["甲", "乙"])?;` 可直接把文本数组或切片拼成一段有归属的文本，由 `joined.view()` 读取 `甲, 乙`。分隔符只出现在相邻元素之间，空数组产生空文本，空元素保留原来的位置。动态文本列表仍可用其 `join` 方法。

`unicode::lower(value)?`、`unicode::upper(value)?` 和 `unicode::casefold(value)?` 返回自有文本，使用随 Y 分发的 Unicode 15.0.0 数据。例如 `unicode::upper("Straße")?` 得到 `STRASSE`，`unicode::lower("ΟΣ")?` 得到 `ος`。忽略大小写比较时，对两段文本先调用 `casefold`，再比较视图。转换使用 Unicode 默认规则。参见 [Unicode 默认大小写算法](https://www.unicode.org/versions/Unicode15.0.0/ch03.pdf)。

`span.read_u32_le(offset)?` 从字节片段读取一个小端无符号 32 位整数，返回的 Y `int` 能表示全部 32 位取值。偏移以字节计，可以从任意对齐位置读取，包含字节字面量和切片。

需要多次拼接文本时，用 `using auto builder = strings::Builder();` 建立文本构建器，再调用 `builder.append(value)?`。`using auto combined = builder.build()?;` 取得当前内容的独立副本。`builder.byte_size()` 返回 UTF-8 字节数，`builder.clear()` 清空后仍可继续写入。已有字节缓冲区可用 `buffer.append_text(value)?` 直接追加 UTF-8。

目录读法与文件一致。用 `using auto directory = fs::open_dir(u8"资料")?;` 打开目录，再用 `while (directory.next()?)` 逐项读取。`directory.name()?` 得到当前项的短名称，到下次推进或关闭前有效。`is_file()` 和 `is_dir()` 判断普通文件和目录，符号链接按其他项处理。枚举沿用系统顺序。目录结束时 `next()?` 返回 `false`，读取失败或遇到无效编码的文件名时返回错误。处理掉编码错误后可以继续读取下一项。复制文件名时分配失败，重试 `next()` 会从同一项继续。

要打开某一项，可以写 `using auto path = fs::child_path(u8"资料", directory.name()?)?;`，再把 `path.view()` 传给文件接口。`child_path()` 接收单个文件名或目录名，会选用本机的路径分隔符。普通 Windows 路径还会拒绝保留字符、设备名以及会被系统裁掉的尾部空格或句点。扩展路径可保留其文件名语义。[Windows 文件命名规则](https://learn.microsoft.com/en-us/windows/win32/fileio/naming-a-file)

用 `using auto line = file.read_line()?;` 从当前位置读取一行 UTF-8 文本。`line.is_some()` 为 `false` 表示已读到当时的文件末尾，为 `true` 时用 `line.value()?` 取出内容，空行的内容是空文本。换行符 LF 或 CRLF 不计入内容与长度。默认每行最多读取 16 MiB，可用 `maximum` 指定字节上限。遇到超长内容或无效 UTF-8 时，读取器会恢复到该行的起点。同一个文件后来有追加时，可以在现有读取器上继续读取。

```y
import std.text as strings;

using auto line = strings::format(u8"记录 {} 条，完成 {}", count, ready)?;
out(line.view());
```

`strings::format` 接受 `text`、`int`、`real` 和 `bool`。每个 `{}` 按顺序接收一个值，`{{` 和 `}}` 输出字面花括号。编译器会检查字面模板的格式和参数数量，运行时读入的模板通过 `Result<OwnedText>` 报告错误。原生程序直接生成最终的 UTF-8 文本，每个参数只求值一次。

只输出时可调用 `io::print_format(u8"记录 {} 条\n", count)?;`。它使用同样的模板规则并返回 `Status`。动态模板先完整校验，原生输出使用小块栈缓冲直接写入标准输出。

`strings::contains`、`starts_with` 和 `ends_with` 返回布尔值。`strings::find(source, needle)` 返回第一个匹配位置的 `Option<int>`，`strings::rfind(source, needle)` 返回最后一个匹配位置。下标和 `len` 都按 Unicode 码点计数。空字符串在 `find` 中匹配位置零，在 `rfind` 中匹配 `len(source)`。`strings::slice(source, start, count)` 返回独立的拥有文本，越界时返回错误。`strings::trim(source)` 去掉前后具有 `White_Space` 属性的码点。[Unicode 字符属性表](https://www.unicode.org/Public/17.0.0/ucd/PropList.txt)

`strings::partition(source, separator)?` 在第一个匹配处分成三段，`strings::rpartition(source, separator)?` 在最后一个匹配处分段。用 `using auto parts=...` 持有结果，调用 `parts.before()`、`parts.separator()` 和 `parts.after()`。三段由结果持有，可以在输入释放后读取。方法返回的文本视图在结果关闭前有效。找不到分隔符时，`partition` 把原文放在第一段，`rpartition` 把原文放在最后一段，其余两段为空。空分隔符返回错误。

```y
using auto parts=text::partition("方式=原生=调试", "=")?;
println(parts.before());     // 方式
println(parts.separator());  // =
println(parts.after());      // 原生=调试
```

`strings::compare(left, right)` 根据原始 Unicode 码点序列返回 `-1`、`0` 或 `1`。文本比较运算符及 `TextList.sort()` 使用相同的顺序。`TextList.sorted()` 返回独立副本，可继续使用其中的文本，即使源列表已经关闭。

`strings::count(source, needle)` 统计从左到右的非重叠匹配。例如 `strings::count("aaaaa", "aa")` 返回 `2`。空子串会匹配每个码点之间的位置以及两端，结果为 `len(source) + 1`。

`time::parse_utc("2024-02-29T12:30:01.6Z")?` 返回 Unix 毫秒。格式以 `Z` 结尾，小数秒可省略，也可写一到三位。`time::format_utc(millis)?` 返回带三位小数秒的拥有文本。支持公历 1 年至 9999 年，无效时间文本返回错误码 `-1`，超出日历范围的毫秒返回 `-2`。当前时间可以直接从 `time::now_millis()` 取得。

`time::parse_iso("1970-01-01T05:30:00+05:30")?` 得到 `0`。时间文本须带 `Z`、`+HH:MM` 或 `-HH:MM`，可省略小数秒或写至多三位。`time::format_iso(millis,offset_minutes=330)?` 用 `+05:30` 显示同一时刻，零偏移写 `Z`。偏移量以分钟作单位，允许 `-1439` 到 `1439`。日历校验使用公历和 0 至 59 秒，与 Unix 毫秒的表示一致。[时间文本格式](https://www.rfc-editor.org/rfc/rfc3339.html)

普通函数、类方法和构造函数都可以按参数类型重载。调用时检查参数类型、引用和数组形状。字符串字面量优先匹配 `text`，固定数组优先匹配精确的形状，形状匹配也允许数组转换成一维切片。同等匹配程度时优先使用较少的默认参数。只读对象调用 `const` 方法。诊断会列出当前作用域能调用的候选函数。

原生函数读取或修改这块缓冲区时，库作者可以用 `--packed-arg SYMBOL:POSITION`。项目清单写 `packed_args = ["symbol:1"]`。它接入 `uint8_t*` 和紧跟的整数长度，或 C++20 的 `std::span<uint8_t>`。指针或元素声明为 `const` 时保留只读签名。生成的公开 Y 接口用 `std.bytes::Span` 作为一个参数。

当原生返回 `std::vector<uint8_t>` 或 `std::span<uint8_t>` 时，公开绑定把内容复制到 Y 持有的 `Result<Buffer>`。同样可以处理 `std::expected` 包装的字节结果。成功时复制有效字节，失败时保留原生整数或枚举错误码。

调用前检查片段的范围、有效期和固定长度，原生函数取得的是缓冲区的原地址。互相重叠的片段也共享写入。库只在调用期间借用地址，原生函数可以保留自己的副本。调用中如果回调释放了拥有者，原缓冲区等最外层借用结束后回收。原生函数已经完成的写入会留在缓冲区。

公开绑定里的 C++ `std::vector<uint8_t>` 和 `std::span<uint8_t>` 系列返回值对应 `Result<bytes::Buffer>`。Y 在归还原生值前复制一次，并按实际长度保存。调用方可用 `using auto data = codec::read()?;` 接手缓冲区，按需切片、遍历或直接写文件。

字节片段的长度按字节计数。读取和遍历获得范围为 0 到 255 的整数，写入时检查这个范围。经绑定传给 C/C++ 时使用原存储的 `uint8_t` 布局。

文本包含有效的 UTF-8。接收二进制输入的程序按需显式解码成文本。传给带长度的原生接口时保留全部字节，传给零结尾的接口时由适配器检查内嵌零。原生结果要在原对象释放前转换成有明确归属的 Y 文本。借用区间沿用拥有对象的生命周期，调用结束后及时释放临时编码缓冲区。

## 原生目标选择

现有清单可按系统、架构和 ABI 声明原生输入。`yc run` 和 `yc build` 根据构建所用的编译器选择分支，ABI 表可覆盖同一平台表的字段。包锁校验所有随包输入的内容，交付清单记录实际选择的分支。当前标签区分所属平台和 C 运行环境。分发 C++ 二进制还需约定 C++ 标准库、工具集和相关编译选项。按目标锁定系统依赖版本以及在约束下自动选择兼容工具链属于后续设计。

原生构建先确定目标平台和架构，读取锁定的 ABI，再选择匹配的编译器和包产物。初次锁定某个目标时，先确定依赖包支持的共同 ABI。本机已安装的编译器用于选择默认项，用户也可以显式锁定目标 ABI，再恢复对应的构建环境。几个库对 ABI 的要求无法同时满足时，诊断列出冲突的库与可用的目标。应用始终使用相同的模块签名。

构建计划记录已选目标、原生源文件、头文件、链接输入、运行时文件和各自的包来源。`run`、`test`、`build` 与调试入口使用同一个构建计划。

原生输入有三种来源。源码由目标编译器构建。随包的二进制按目标 ABI 选择。系统依赖由目标系统的工具查询并传入原生编译器。同一个包可组合这些来源。原生库从哪里分配资源，绑定就应当在哪里释放资源，尤其是依赖特定 C++ 运行时的对象。

Y 模块以源码和公开类型接口交付，应用编译时决定内部值布局。C/C++ 二进制文件使用自己的平台 ABI。Y 与原生库之间生成的调用代码遵循该 ABI，并且与项目选择的目标一起缓存。这样，包可以同时提供易读的 Y 接口和已有原生库的二进制产物。

锁文件保留同一套 Y 包版本，以及每个目标实际选中的原生产物及校验值。系统提供的库记录包名、版本与 ABI 约束。增添目标时，优先复用已锁版本，为新目标补充产物记录。锁定版本没有该目标产物时，给出具体包名和缺少的目标，由用户通过更新依赖选取支持版本。

编译器与包管理器负责配置解析和构建。Windows 应用从可执行文件所在目录加载随包分发的 DLL。所需文件来自所选包的清单，由交付阶段复制到程序目录。Linux 的随包共享库遵循相对库路径约定，使用系统共享库的包在交付清单记录系统要求。

## 环境和编辑器入口

项目清单保存入口和构建配置，依赖锁保存包和目标产物，环境锁保存 Y 工具链分发版本。配置引用项目相对路径，锁记录可移植的身份和内容校验值。宿主工具的实际安装路径由当前机器在启动构建时解析。

添加或升级库时，包管理器先在内存里应用依赖变更，优先复用仍满足约束的已锁版本。求解成功后更新清单。用 `yc lib lock` 把选定的版本和产物写入锁文件。遇到版本冲突时，诊断会列出造成冲突的依赖链和各自要求。

两个来源声明同一个包名和版本时，也会核对包内容。内容有差异时会列出两条依赖链。指定版本范围时，求解器会继续尝试范围内可兼容的版本。

同一个项目运行、测试和按 F5 调试时，都从清单读取入口、平台与依赖。默认调试配置来自项目，编辑器根据平台与编译器选择可用的原生调试后端。用户有多个入口或需要传参时，可以显式选择项目配置。

编辑器从已恢复包的 Y 接口提供模块名补全、跳转和参数提示。正在输入的源码按同一套语义分析。原生调用失败时，调试器优先显示应用调用位置和包给出的错误。需要深入处理绑定时，可以看到对应的原生符号和绑定声明。

## 原生产物发布

开发运行和调试可使用构建缓存下的可执行目录。正式构建在临时目录完成链接和依赖组装。成功后发布新的成果目录，记录可执行文件、目标 ABI、运行时依赖与来源。随后更新本次产物的位置记录。失败时仍可以运行上一次成功的产物。

应用可以为程序指定可分发的名称，按文件声明要随包携带的资源。资源路径相对于应用目录。组装完成后，清单通过内容校验值记录程序、动态库和应用资源。应用的配置和数据可通过同一套目录结构发布。

这一流程同时避免应用目录的冲突。同名且内容相同的共享库只保留一份。内容不同的共享库在组装时给出冲突，列出两个来源。正式构建每次都组装完整目录，升级某个包时不会继承旧目录里已经移除的依赖。

## 原生程序怎样减少固定开销

类型检查确定数值表示、资源清理和错误路径以后，原生后端可以把普通局部值降级为 C 局部变量，把直接调用降级为 C 函数调用。C/C++ 编译器负责寄存器分配和平台调用约定。Y 仍保留源代码要求的边界、溢出和资源检查，调试位置也从同一份源信息生成。

当前按整个程序选择原生降级方式。整数、实数、静态文本、经过范围验证的局部定长数组，以及无环的直接调用，都可以编译成 C 局部存储和函数。只收发数值或枚举的普通 C/C++ 函数也能在这个模式中调用，沿用原生类型范围检查和调用位置。需要借用内存、传入回调或生成详细调试信息的程序使用完整后端。两条路径共享包解析、链接参数和发布流程，与 VM 使用同一套前端语义。

Linux 的 `-O s` 发布构建还会在链接时移除未使用的 C 和 C++ 函数及数据。`--native-debug` 构建保留调试信息。项目可以在 `[native]` 中设置 `optimization = "s"`。

前端照常解析、检查类型和生成 IR。原生阶段从程序入口追踪可达代码，按普通调用划分函数，并为每个分支维护当前栈形状、已分配的局部槽以及已赋值的变量。分支汇合时只保留所有来路确定已赋值的槽。数组访问还要求索引可检查，索引可能命中的槽在读取前已经初始化。调用通过 C 参数和返回值传递，整数溢出、实数转换和数组越界使用现有的 Y 检查。

选路的边界是整个程序。程序入口、终止状态和溢出诊断由现有工具链传递，以便同一份 Y 代码在两条原生路径上有相同的行为。首轮比较同一程序的生成 C、原生产物大小和实际运行输出，再逐步加入对象和原生接口。

能按原生布局借用的数据直接交给原生函数。值语义、编码变化和生命周期延长由绑定安排转换。文本常量可放入只读数据区。运行时服务按程序使用情况链接，原生应用只打包本程序需要的共享库。这样可以分别控制语言核心的固定占用与第三方库自身的体积。

## 首批交付顺序

1. **模块消费**。从已有 `.ylib` 读取公开模块，只让应用写 `import` 和普通函数调用。以 zlib 的单函数接口建立最小可用流程，同时让补全使用导出信息。
2. **资源管理**。用本地 SQLite 连接、语句和错误结果落地作用域清理与 `Result`。先支持函数调用期间的借用，再扩展可声明生命周期的接口。
3. **值的传递**。用 fmt 设计普通文本返回，用 zlib 设计紧凑字节切片。沿用已有数组与外部声明，让低层代码可逐步迁移。
4. **完整交付**。让同一个 SQLite 模块在 Windows 和 Linux 选用合适的原生产物，从单一项目配置运行、调试和生成可迁移的应用目录。
