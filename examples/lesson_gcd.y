int a = 20;
int b = 12;
while (b != 0) {
    a, b = b, a % b;
}
outnum(a);
