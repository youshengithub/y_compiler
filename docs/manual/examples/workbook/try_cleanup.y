
import std.io as io;
import std.result as result;

void clean(int value) {
    outnum(value); out(" ");
}

result::Status fail() {
    return result::failure_with(8, u8"样本失败");
}

int main() {
    try {
        defer clean(1);
        defer clean(2);
        fail()?;
        out("unreachable");
    } catch (result::Error error) {
        outnum(error.code); out(" ");
        io::println(error.message);
    }
    io::println(u8"继续");
    return 0;
}
