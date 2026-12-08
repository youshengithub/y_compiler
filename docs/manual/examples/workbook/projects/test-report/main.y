
import std.args as args;
import std.text as strings;
import std.result as result;

int main() {
    if (args::count() != 1) {
        return 7;
    }
    auto input = args::get(0);
    if (!input.is_ok()) {
        return 7;
    }
    using auto value = input.value();
    auto count = strings::parse_int(value.view());
    if (!count.is_ok()) {
        return 7;
    }
    outnum(count.value() * 2); out("\n");
    return 0;
}
