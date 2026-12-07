
import std.fs as fs;
import std.io as io;
import std.result as result;

result::Status main() {
    using auto reader = fs::open("fixtures/local-note.txt")?;
    auto rejected = reader.read_line(maximum=5);
    outnum(rejected.error().code); out("\n");

    using auto first = reader.read_line(maximum=6)?;
    using auto second = reader.read_line()?;
    using auto finished = reader.read_line()?;
    io::println(first.value()?);
    io::println(second.value()?);
    io::print_format("end={}\n", !finished.is_some())?;
    return result::success();
}
