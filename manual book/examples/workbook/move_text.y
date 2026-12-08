
import std.io as io;
import std.text as strings;
import std.result as result;

result::Result<strings::OwnedText> title(int count) {
    using auto digits = strings::decimal(count)?;
    using auto output = strings::concat(u8"条目数 ", digits.view())?;
    return move(output);
}

result::Status main() {
    using auto owned = title(42)?;
    text view = owned.view();
    io::println(view);
    outnum(len(view)); out(" ");
    outnum(byte_len(view)); out("\n");
    return result::success();
}
