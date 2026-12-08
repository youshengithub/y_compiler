
int tri(int n) {
    if (n <= 0) {
        return 0;
    }
    return n + tri(n - 1);
}

int main() {
    outnum(tri(8)); out("\n");
    return 0;
}
