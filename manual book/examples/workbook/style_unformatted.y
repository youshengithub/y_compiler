
int calculate(int left, int right) {
if (right != 0) {
return left + right;
}
return left;
}

int main() {
int value = calculate(
6,
36);
outnum(value);
out("\n");
return 0;
}
