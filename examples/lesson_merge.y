// L 和 R 标记当前取出的元素来自哪一边。
auto a = [1, 4, 6];
auto b = [2, 4, 5];
int merged[6];
int i = 0;
int j = 0;
for (int k = 0; k < len(merged); k++) {
    if (j == len(b) || (i < len(a) && a[i] <= b[j])) {
        merged[k] = a[i];
        i++;
        out(76);
    } else {
        merged[k] = b[j];
        j++;
        out(82);
    }
}
