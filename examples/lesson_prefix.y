auto items = [2, 1, 4, 3, 5];
int sums[6];
sums[0] = 0;
for (int i = 0; i < len(items); i++) {
    sums[i + 1] = sums[i] + items[i];
}
// 查询左闭右开区间 [start, end)。
int start = 1;
int end = 4;
outnum(sums[end] - sums[start]);
