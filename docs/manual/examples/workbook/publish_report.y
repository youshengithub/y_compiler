
import std.fs as fs;
import std.io as io;
import std.result as result;

result::Status main() {
    text report = u8"任务完成\n项目=3\n";
    fs::write_text("manual-report.txt", report)?;
    using auto readback = fs::read_text("manual-report.txt")?;
    auto meta = fs::info("manual-report.txt")?;
    bool same = readback.view()==report;
    out(readback.view());
    io::print_format("same={}; size={}\n",
        same, meta.size())?;
    return result::success();
}
