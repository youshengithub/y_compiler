// 从 0 出发，行 u 列 v 为 1 表示有边 u → v。
auto edges = [
    [0, 1, 1, 0, 0],
    [0, 0, 0, 1, 0],
    [0, 0, 0, 1, 0],
    [0, 0, 0, 0, 1],
    [0, 0, 0, 0, 0]
];
auto dist = [0, -1, -1, -1, -1];
int queue[5];
int head = 0;
int tail = 1;
queue[0] = 0;
while (head < tail) {
    int u = queue[head];
    head++;
    for (int v = 0; v < len(dist); v++) {
        if (edges[u][v] && dist[v] == -1) {
            dist[v] = dist[u] + 1;
            queue[tail] = v;
            tail++;
        }
    }
}
outnum(dist[4]);
