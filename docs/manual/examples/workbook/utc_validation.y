
#include <utc_time.y>
#include <stdio.y>

int main() {
    UtcDateTime value;
    int text_data[25];
    if (value.from_millis(0) != 0) { return 1; }
    int used = value.format(text_data, len(text_data));
    if (used < 0) { return 2; }
    print_str(text_data, used); out("\n");

    auto invalid = "2023-02-29T01:02:03.004Z";
    int state = value.parse(invalid, len(invalid)-1);
    outnum(state); out("\n");
    return 0;
}
