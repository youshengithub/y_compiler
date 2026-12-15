class Box {
    int count;
    void add(int step) {
        this.count += step;
    }
};
Box box;
box.count = 5;
box.add(2);
outnum(box.count);
