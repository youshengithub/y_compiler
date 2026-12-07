
import std.io as io;
import std.result as result;
import std.text as strings;

result::Status main() {
    try {
        using auto detail = strings::concat(u8"缺少", u8"配置")?;
        result::failure_with(9, detail.view())?;
    } catch (result::Error error) {
        io::println(error.message);
    }
    return result::success();
}
