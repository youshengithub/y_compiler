
import std.iter as iter;

int main() {
    auto values = iter::range(5, -1, -2);
    outnum(len(values)); out("\n");
    for (auto index, auto value in values) {
        outnum(index); out("="); outnum(value); out(" ");
    }
    out("\n");
    for (auto value in values) {
        outnum(value); out(" ");
    }
    out("\n");

    auto near_limit = iter::range(9223372036854775806,
        9223372036854775807, 2);
    outnum(len(near_limit)); out(" ");
    outnum(len(iter::range(3, 1))); out("\n");
    return 0;
}
