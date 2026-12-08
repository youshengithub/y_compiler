
void release(int number) {
    outnum(number);
    out(" ");
}

int process() {
    defer release(1);
    {
        defer release(2);
        defer release(3);
        return 42;
    }
}

int main() {
    outnum(process()); out("\n");
    return 0;
}
