
void bump(int items[]) {
    for (ref item in items) {
        item += 10;
    }
}

int sum(const int items[]) {
    int total = 0;
    for (auto item in items) {
        total += item;
    }
    return total;
}

int main() {
    auto values = [1, 2, 3, 4, 5];
    auto part = slice(values, 1, 3);
    bump(part);
    for (auto item in values) {
        outnum(item); out(" ");
    }
    out("\n");
    outnum(sum(part)); out(" ");
    outnum(len(slice(values, 5, 0))); out("\n");
    return 0;
}
