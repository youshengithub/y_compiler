
import std.bytes as bytes;
import std.io as io;
import std.result as result;

result::Status main() {
    auto record = b"123456789";
    auto part = record.slice(0, 3)?;
    io::print_format("full={}\n", record.crc32()?)?;
    io::print_format("part={}\n", part.crc32()?)?;
    io::print_format("readonly={}\n", !record.is_writable())?;
    return result::success();
}
