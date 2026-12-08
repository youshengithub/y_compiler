
int compute(int width, int height = 3, int offset = 0) {
    return width * height + offset;
}

int main() {
    auto result = compute(width=4, height=10, offset=2);
    outnum(result); out("\n");
    return 0;
}
