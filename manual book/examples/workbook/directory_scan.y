
import std.fs as fs;
import std.io as io;
import std.result as result;

result::Status main() {
    using auto directory = fs::open_dir("fixtures/listing")?;
    int files = 0;
    int directories = 0;
    while (directory.next()?) {
        if (directory.is_file()) {
            using auto path = fs::child_path("fixtures/listing", directory.name()?)?;
            using auto item = fs::read_text(path.view())?;
            if (item.view()==u8"alpha\n") {
                files += 1;
            }
        } else if (directory.is_dir()) {
            directories += 1;
        }
    }
    io::print_format("files={files}; directories={directories}\n",
        files=files, directories=directories)?;
    return result::success();
}
