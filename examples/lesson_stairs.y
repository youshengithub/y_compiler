// 每次走 1 级或 2 级，表中可记录 0 到 6 级。
int n = 6;
int ways[7];
ways[0] = 1;
ways[1] = 1;
for (int i = 2; i <= n; i++) {
    ways[i] = ways[i - 1] + ways[i - 2];
}
outnum(ways[n]);
