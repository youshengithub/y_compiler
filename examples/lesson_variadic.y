int total(int... values) {
    int sum = 0;
    for (auto n in values) {
        sum += n;
    }
    return sum;
}
outnum(total(2, 3, 4));
