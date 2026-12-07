
import std.bytes as bytes;
import std.text as strings;
import std.io as io;
import std.result as result;

result::Status main() {
    using auto buffer = bytes::allocate(3)?;
    auto view = buffer.view();
    view.set(0, 0xE7)?;
    view.set(1, 0x8C)?;
    view.set(2, 0xAB)?;
    auto rejected = view.set(0, 256);
    outnum(rejected.error().code); out("\n");

    using auto decoded = strings::from_utf8(view)?;
    io::println(decoded.view());
    outnum(view.get(0)?); out(" ");
    outnum(view.size()); out("\n");
    return result::success();
}
