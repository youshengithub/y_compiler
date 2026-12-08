
import std.io as io;
import std.text as strings;
import std.result as result;

result::Status main() {
    using auto fields = strings::split(u8"猫|狗||兔|", u8"|")?;
    int count = 0;
    while (fields.next()?) {
        text current = fields.value()?;
        count += 1;
        io::print_format("{number}: [{field}]\n",
            number=count, field=current)?;
    }
    io::print_format("共 {} 项\n", count)?;
    return result::success();
}
