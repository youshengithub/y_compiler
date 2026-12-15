// n 为非负整数，只计算一次较小的幂。
int power(int base, int n) {
    if (n == 0) { return 1; }
    int half = power(base, n / 2);
    int square = half * half;
    if (n % 2 == 1) { return square * base; }
    return square;
}
outnum(power(2, 5));
