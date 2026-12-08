
int increment(int input) {
    return input + 1;
}

int triple(int input) {
    return input * 3;
}

auto apply(auto action, auto value) {
    return action(value);
}

int main() {
    auto callable = &increment;
    outnum(apply(callable, 13)); out(" ");
    callable = &triple;
    outnum(apply(callable, 14)); out("\n");
    return 0;
}
