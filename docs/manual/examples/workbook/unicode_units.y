
int main() {
    text label = u8"中Y";
    outnum(len(label)); out(" ");
    outnum(byte_len(label)); out("\n");

    for (auto index, auto point in label) {
        outnum(index); out("="); outnum(point); out(" ");
    }
    out("\n");

    text script = """SELECT 1
    WHERE 1 = 1""";
    out("["); out(script); out("]\n");
    return 0;
}
