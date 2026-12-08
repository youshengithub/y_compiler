
#include <json.y>

int main() {
    auto source = "[4,]";
    JsonReader reader;
    if (reader.init(source, len(source)-1) != 0) { return 2; }

    int event = reader.next();
    while (event > JSON_END) {
        event = reader.next();
    }
    outnum(event); out(" ");
    outnum(reader.error_index()); out("\n");
    return (event == JSON_ERROR) ? 3 : 0;
}
