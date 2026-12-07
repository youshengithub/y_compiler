
import std.args as args;
import std.io as io;
import std.text as strings;
import std.result as result;

result::Status main() {
    using auto options = args::Reader();
    while (options.next()?) {
        text label = options.name()?;
        if (!options.is_option()) {
            io::print_format("path={}\n", label)?;
            continue;
        }

        if (label == u8"title") {
            using auto value = options.take_value()?;
            io::print_format("title={}\n", value.view())?;
        } else if (label == u8"n") {
            using auto value = options.take_value()?;
            int count = strings::parse_int(value.view())?;
            io::print_format("count={}\n", count)?;
        } else {
            return result::failure_with(2, u8"未知选项");
        }
    }
    return result::success();
}
