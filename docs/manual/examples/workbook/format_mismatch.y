
import std.io as io;
import std.result as result;

result::Status main() {
    io::print_format("{quantity} items\n", count=3)?;
    return result::success();
}
