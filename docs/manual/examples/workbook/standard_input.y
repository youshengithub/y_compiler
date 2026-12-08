
import std.io as io;
import std.result as result;

result::Status main() {
    int lines = 0;
    while (true) {
        using auto line = io::read_line()?;
        if (!line.is_some()) {
            break;
        }
        text value = line.value()?;
        lines += 1;
        io::print_format("{number}: [{body}], len={length}\n",
            number=lines, body=value, length=len(value))?;
    }
    io::print_format("lines={}\n", lines)?;
    return result::success();
}
