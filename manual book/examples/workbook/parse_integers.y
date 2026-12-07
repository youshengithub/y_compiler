
import std.text as strings;

int main() {
    auto minimum = strings::parse_int(u8" -9_223_372_036_854_775_808 ");
    auto hex = strings::parse_int(base=0, source=u8"0xff");
    auto overflow = strings::parse_int(u8"9223372036854775808");
    auto invalid = strings::parse_int(u8"1__2");
    auto broken_base = strings::parse_int(u8"51", 1);

    outnum(minimum.value()); out("\n");
    outnum(hex.value()); out("\n");
    outnum(overflow.error().code); out(" ");
    outnum(invalid.error().code); out(" ");
    outnum(broken_base.error().code); out("\n");
    return 0;
}
