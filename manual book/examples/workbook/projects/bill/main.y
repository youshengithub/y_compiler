
import std.args as args;
import std.fs as fs;
import std.io as io;
import std.math as math;
import std.result as result;
import std.text as strings;

result::Status summarize(text path) {
    using auto reader = fs::open(path)?;
    int count = 0;
    int total = 0;
    int line_number = 0;
    while (true) {
        using auto line = reader.read_line()?;
        if (!line.is_some()) {
            break;
        }
        line_number += 1;
        using auto clean = strings::trim(line.value()?)?;
        if (len(clean.view()) == 0) {
            continue;
        }

        auto parsed = strings::parse_int(clean.view());
        if (!parsed.is_ok()) {
            io::print_format("invalid line {}\n", line_number)?;
            return result::failure_with(3, u8"金额不是有效整数");
        }
        auto next_total = math::checked_add(total, parsed.value());
        if (!next_total.is_ok()) {
            io::print_format("overflow at line {}\n", line_number)?;
            return result::failure_with(4, u8"累计金额超出整数范围");
        }
        total = next_total.value();
        count += 1;
    }
    io::print_format("items={items}; total={total}\n",
        items=count, total=total)?;
    return result::success();
}

result::Status main() {
    if (args::count() != 1) {
        return result::failure_with(2, u8"需要一个输入文件路径");
    }
    using auto selected = args::get(0)?;
    return summarize(selected.view());
}
