// 在 VM 回放中找到 sum 的第三层调用，再点击上一层查看 n 和 local。
// 函数返回后再次调用 sum，观察相同内存地址的新调用编号。
int sum(int n) {
    int local = n * 10;
    if (n <= 1) {
        return local;
    }
    int part = sum(n - 1);
    return local + part;
}

// input 借用全局数组。展开 input，点元素可定位到实际保存数据的帧。
int probe(int input[3], int scale) {
    int local[2];
    local[0] = scale;
    local[1] = input[1];
    return local[0] + local[1];
}

struct Point {
    int x;
    int y;
};

Point point;
point.x = 7;
point.y = 9;
auto data = [2, 5, 8];
int total = sum(3);
total = total + sum(2);
outnum(total);
out(10);
int result = probe(data, 7);
outnum(result);
out(10);
