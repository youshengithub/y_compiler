
import std.bytes as bytes;
import std.fs as fs;
import std.io as io;
import std.result as result;

result::Status main() {
    auto source = b"AB\0Z";
    using auto payload = bytes::copy(source)?;
    auto middle = payload.view().slice(1, 2)?;
    fs::write_bytes("manual-payload.bin", middle)?;

    using auto restored = fs::read_bytes("manual-payload.bin")?;
    auto selected = restored.view();
    io::print_format("size={size}; first={first}; second={second}\n",
        size=selected.size(), first=selected.get(0)?, second=selected.get(1)?)?;
    return result::success();
}
