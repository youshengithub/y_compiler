// 数组按升序排列，low 和 high 都属于候选区间。
auto items = [1, 3, 5, 7, 9, 11, 13];
int target = 3;
int low = 0;
int high = len(items) - 1;
int index = -1;
while (low <= high) {
    int mid = low + (high - low) / 2;
    if (items[mid] == target) {
        index = mid;
        break;
    }
    if (items[mid] < target) {
        low = mid + 1;
    } else {
        high = mid - 1;
    }
}
outnum(index);
