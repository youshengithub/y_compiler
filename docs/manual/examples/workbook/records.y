
class Pair {
    int left;
    int right;

    void init(int a, int b) {
        left = a;
        right = b;
    }
};

Pair make_pair(int start) {
    return Pair(start, start + 10);
}

int main() {
    auto [left, right] = make_pair(6);
    auto [first, _, third] = [2, 3, 5];
    outnum(left); out(" ");
    outnum(right); out("\n");
    outnum(first); out(" ");
    outnum(third); out(" ");
    outnum(make_pair(8).right); out("\n");
    return 0;
}
