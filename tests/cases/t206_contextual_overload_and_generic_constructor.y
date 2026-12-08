class Box {
    int reading;
    void init(int value) { reading=value; }
};

T create<T>(int value) { return T(value); }

int measure(const int values[]) { return 20+len(values); }
int measure(const text values[]) { return len(values[0])+len(values[1]); }
int sizes(const text first[],const text second[]) { return len(first[0])+len(second[1]); }

int main() {
    println(create<Box>(41).reading);
    println(measure([1,2,3]));
    println(measure(["梨","different"]) - 3);
    println(sizes(["ab","梨"],["甲","桃🍐花"]));
    return 0;
}
