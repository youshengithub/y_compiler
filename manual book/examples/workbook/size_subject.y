
import std.io as io;
import std.result as result;

result::Status main() {
    int value = 6 * 7;
    io::print_format("结果 {}\n", value)?;
    return result::success();
}
