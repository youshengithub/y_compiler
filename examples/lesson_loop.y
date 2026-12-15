// 循环条件比循环体多执行几次？
auto total = 0;
int i = 1;
while (i <= 3) {
    total = total + i;
    i = i + 1;
}
outnum(total);
