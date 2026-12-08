
import std.args as args;
import std.io as io;
import std.result as result;
import std.text as strings;

result::Status main() {
    int count = 3;
    if (args::count() == 1) {
        using auto value = args::get(0)?;
        count = strings::parse_int(value.view())?;
    } else if (args::count() > 1) {
        return result::failure_with(2, u8"只能提供一个值");
    }
    io::print_format("count={}\n", count)?;
    return result::success();
}
