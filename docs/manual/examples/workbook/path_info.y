
import std.fs as fs;
import std.io as io;
import std.result as result;

result::Status main() {
    auto parts = fs::path_parts(u8"reports/summary.v2.txt")?;
    using auto name = parts.name()?;
    using auto stem = parts.stem()?;
    using auto suffix = parts.suffix()?;
    io::print_format("{name}|{stem}|{suffix}\n",
        name=name.view(), stem=stem.view(), suffix=suffix.view())?;

    auto input = fs::info("fixtures/local-note.txt")?;
    auto absent = fs::info("fixtures/__missing__.txt")?;
    io::print_format("file={}; bytes={}; missing={}\n",
        input.is_file(), input.size(), !absent.exists())?;
    return result::success();
}
