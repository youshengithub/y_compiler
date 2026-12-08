int checks;

bool check(int expected) {
    checks++;
    return checks == expected;
}

text unexpected() {
    println("unexpected assertion message");
    return "failed";
}

int assert(int value) {
    return value + 1;
}

int main() {
    println(assert(3));
    assert check(1), unexpected();
    assert (check(2) && !false), unexpected();
    assert !false;
    assert check(3) || check(4);
    println(checks);
    return 0;
}
