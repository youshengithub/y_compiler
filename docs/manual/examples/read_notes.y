import std.args as args;
import std.fs as fs;
import std.io as io;
import std.result as result;

result::Status show_notes(text path) {
    auto information = fs::info(path)?;
    if (!information.is_file()) {
        return result::failure_with(2, u8"请提供已有的笔记文件");
    }

    using auto input = fs::open(path)?;
    int lines = 0;
    while (true) {
        using auto line = input.read_line()?;
        if (!line.is_some()) {
            break;
        }
        text value = line.value()?;
        lines += 1;
        io::print_format("{line}: {value}\n", line=lines, value=value)?;
    }

    io::print_format("共 {lines} 行\n", lines=lines)?;
    return result::success();
}

result::Status main() {
    if (args::count() == 0) {
        return show_notes(u8"notes.txt");
    }
    using auto path = args::get(0)?;
    return show_notes(path.view());
}
