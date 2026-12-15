auto items = [4, 1, 2, 7, 1, 3];
int width = 3;
int left = 0;
int sum = 0;
int best = 0;
for (int right = 0; right < len(items); right++) {
    sum += items[right];
    if (right - left + 1 > width) {
        sum -= items[left];
        left++;
    }
    if (right - left + 1 == width) {
        if (left == 0 || sum > best) {
            best = sum;
        }
    }
}
outnum(best);
