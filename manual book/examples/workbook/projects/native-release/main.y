
import std.fs as fs;
import std.result as result;

result::Status main() {
    using auto report = fs::read_text("report.txt")?;
    out(report.view());
    return result::success();
}
