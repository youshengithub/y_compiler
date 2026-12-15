// 在升序数组中找两个不同的位置。
auto items = [1, 3, 4, 6, 9];
int target = 7;
int left = 0;
int right = len(items) - 1;
while (left < right) {
    int sum = items[left] + items[right];
    if (sum == target) { break; }
    if (sum < target) {
        left++;
    } else {
        right--;
    }
}
if (left < right) {
    outnum(left);
    out(32);
    outnum(right);
} else {
    outnum(-1);
}
