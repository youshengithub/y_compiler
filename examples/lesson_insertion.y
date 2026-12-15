auto items = [5, 1, 4, 2];
int moves = 0;
for (int i = 1; i < len(items); i++) {
    int key = items[i];
    int pos = i;
    while (pos > 0 && items[pos - 1] > key) {
        items[pos] = items[pos - 1];
        pos--;
        moves++;
    }
    items[pos] = key;
}
// 输出右移次数，排好序的数字在数组中。
outnum(moves);
