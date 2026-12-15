// 每访问一个格子就计数一次。
int count = 0;
for (int row = 1; row <= 3; row++) {
    for (int col = 1; col <= row; col++) {
        count++;
    }
}
outnum(count);
