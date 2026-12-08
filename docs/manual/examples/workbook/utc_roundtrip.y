
#include <utc_time.y>
#include <stdio.y>

int main() {
    auto source = "2024-02-29T01:02:03.004Z";
    UtcDateTime time;
    if (time.parse(source, len(source)-1) != 0) {
        return 2;
    }

    outnum(time.year); out(" ");
    outnum(time.month); out(" ");
    outnum(time.day); out(" ");
    outnum(time.millisecond); out("\n");

    int formatted[25];
    int size = time.format(formatted, len(formatted));
    if (size < 0) { return 3; }
    print_str(formatted, size); out("\n");
    return 0;
}
