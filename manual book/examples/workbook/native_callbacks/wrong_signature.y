
int increment(int value) {
    return value + 1;
}

int main() {
    auto callable = &increment;
    outnum(callable(10, 20));
    return 0;
}
