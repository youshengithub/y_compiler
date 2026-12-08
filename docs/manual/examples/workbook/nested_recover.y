
import std.io as io;
import std.result as result;

result::Result<int> lookup(int selected) {
    if (selected != 0) {
        return result::ok(selected * 2);
    }
    return result::err_with<int>(19, u8"记录不存在");
}

int main() {
    try {
        try {
            int first = lookup(0)?;
            outnum(first); out("\n");
        } catch (result::Error inner) {
            outnum(inner.code); out(" ");
            io::println(inner.message);
        }
        int second = lookup(21)?;
        outnum(second); out("\n");
    } catch (result::Error outer) {
        outnum(outer.code); out("\n");
    }
    return 0;
}
