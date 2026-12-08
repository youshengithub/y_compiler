
import sqlite;
import fmt;
import std.fs as fs;
import std.io as io;
import std.result as result;

result::Status main() {
    text database = u8"笔记 \U0001F34E.db";
    auto information = fs::info(database)?;
    if (!information.is_file()) {
        return result::failure_with(2, u8"找不到笔记数据库");
    }

    using auto notes = sqlite::open(database)?;
    int count = notes.scalar("""
        SELECT COUNT(*)
        FROM notes
        """)?;
    using auto caption = fmt::count(count)?;
    io::print_format("{caption}\n", caption=caption.view())?;
    return result::success();
}
