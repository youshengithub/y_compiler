
int trace;
int mark(int value) {
    trace = trace * 10 + value;
    return value;
}

int encode(int first, int second = first + 1, int third = 0) {
    return first * 100 + second * 10 + third;
}

int main() {
    int a = encode(third=mark(3), first=mark(1));
    int b = encode(7);
    outnum(a); out(" ");
    outnum(trace); out(" ");
    outnum(b); out("\n");
    return 0;
}
