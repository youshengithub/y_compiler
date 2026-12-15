auto items = [5, 1, 4, 2];
for (int end = len(items) - 1; end > 0; end--) {
    for (int j = 0; j < end; j++) {
        int k = j + 1;
        if (items[j] > items[k]) {
            int temp = items[j];
            items[j] = items[k];
            items[k] = temp;
        }
    }
}
for (int i = 0; i < len(items); i++) {
    if (i > 0) { out(32); }
    outnum(items[i]);
}
