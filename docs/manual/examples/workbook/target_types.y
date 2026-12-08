
T initial<T>() {
    T seed;
    seed = 9;
    return seed;
}

T echo<T>(T value) {
    return value;
}

int main() {
    real half_real = echo(initial()) / 2;
    int half_int = echo(initial<int>()) / 2;
    outnum(half_real); out(" ");
    outnum(half_int); out("\n");
    return 0;
}
