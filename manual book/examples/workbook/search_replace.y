
import std.io as io;
import std.text as strings;
import std.result as result;

result::Status main() {
    text headline = u8"猫狗猫";
    auto first = strings::find(headline, u8"狗");
    auto missing = strings::find(headline, u8"兔");
    outnum(first.value_or(-1)); out(" ");
    outnum(missing.value_or(-1)); out("\n");

    using auto segment = strings::slice(headline, start=1, count=2)?;
    using auto changed = strings::replace(headline,
        old=u8"猫", replacement=u8"兔", count=1)?;
    using auto spread = strings::replace(u8"中Y", "", "-")?;
    io::println(segment.view());
    io::println(changed.view());
    io::println(spread.view());
    return result::success();
}
