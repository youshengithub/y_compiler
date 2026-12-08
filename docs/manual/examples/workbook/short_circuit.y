
int calls;
bool examine() {
    calls += 1;
    return true;
}
int choose(int n) {
    calls += 10;
    return n;
}

int main() {
    bool a = false && examine();
    bool b = true || examine();
    bool c = true && examine();
    int value = (a || b && c) ? choose(7) : choose(8);
    outnum(a); out(" ");
    outnum(b); out(" ");
    outnum(c); out(" ");
    outnum(value); out(" ");
    outnum(calls); out("\n");
    return 0;
}
