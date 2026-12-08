
import std.result as result;
import std.text as strings;
import std.io as io;

result::Status main() {
    using auto owner = strings::concat(u8"你好 ", u8"42")?;
    text preview = owner.view();
    auto maybe = strings::find(preview, u8"42");
    io::println(preview);
    outnum(maybe.value_or(-1)); out("\n");
    return result::success();
}
