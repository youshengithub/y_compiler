import std.io as io;
import std.result as result;

result::Result<int> read(bool available) {
    if (available) {
        return result::ok(12);
    }
    return result::err_with<int>(9, u8"缺少配置");
}

int main() {
    try {
        auto value = read(true)?;
        io::println(value);
        read(false)?;
    } catch (result::Error error) {
        outnum(error.code);
        out(" ");
        io::println(error.message);
    }
    io::println(u8"继续运行");
    return 0;
}
