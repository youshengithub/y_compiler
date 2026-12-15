int cost(int count) {
    guard (count >= 0) else {
        return 0;
    }
    return count * 5;
}
outnum(cost(-2));
