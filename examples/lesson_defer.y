void mark(int n) {
    outnum(n);
}
void demo() {
    defer mark(1);
    defer mark(2);
    mark(3);
}
demo();
