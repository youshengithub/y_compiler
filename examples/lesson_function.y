// 调用函数时，返回地址存在哪里？
int twice(int n) {
    int local = n * 2;
    return local;
}

auto result = twice(4);
outnum(result);
