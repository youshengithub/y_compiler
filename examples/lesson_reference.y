int main() {
    int original = 4;
    ref auto other = original;
    other *= 2;
    outnum(original);
    return 0;
}
