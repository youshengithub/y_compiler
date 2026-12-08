
int main() {
    auto samples = [4, 8, 3, 8, 12];
    int threshold = 8;
    int selected = 0;
    for (auto index, auto sample in samples) {
        if (sample <= threshold) {
            continue;
        }
        outnum(index); out("=");
        outnum(sample); out("\n");
        selected += 1;
    }
    out("count="); outnum(selected); out("\n");
    return 0;
}
