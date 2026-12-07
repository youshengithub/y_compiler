
#include <json_writer.y>
#include <stdio.y>

int main() {
    JsonWriter writer;
    writer.init();
    if (writer.begin_object() != 0) { return 2; }
    int key[8] = "count";
    int flag[8] = "ok";
    if (writer.key(key, 5) != 0) { return 3; }
    if (writer.write_i64(42) != 0) { return 4; }
    if (writer.key(flag, 2) != 0) { return 5; }
    if (writer.write_boolean(1) != 0) { return 6; }
    if (writer.end_object() != 0) { return 7; }

    int output[128];
    int count = writer.copy_to(output, len(output));
    if (count < 0) { return 8; }
    print_str(output, count); out("\n");
    return 0;
}
