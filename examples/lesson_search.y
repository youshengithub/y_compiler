auto items = [3, 5, 7, 9];
int target = 7;
int index = -1;
for (int i = 0; i < len(items); i++) {
    if (items[i] == target) {
        index = i;
        break;
    }
}
outnum(index);
