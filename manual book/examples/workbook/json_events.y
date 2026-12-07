
#include <json.y>

int main() {
    auto source = "[4, 8, 30]";
    JsonReader reader;
    if (reader.init(source, len(source)-1) != 0) { return 2; }
    if (reader.next() != JSON_ARRAY) { return 3; }

    int total = 0;
    int count = 0;
    int item[1];
    int event = reader.next();
    while (event == JSON_NUMBER) {
        if (reader.read_i64(item) != 1) { return 4; }
        total += item[0];
        count += 1;
        event = reader.next();
    }
    if (event != JSON_ARRAY_END || reader.next() != JSON_END) {
        return 5;
    }
    outnum(total); out(" "); outnum(count); out("\n");
    return 0;
}
