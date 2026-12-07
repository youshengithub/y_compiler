
class Box<T> {
    private T value;
    void init(T item) {
        value = item;
    }
    T get() const {
        return value;
    }
};

T twice<T: numeric>(T item) {
    return item * 2;
}

int main() {
    auto integer = Box(5);
    auto decimal = Box(1.25);
    outnum(twice(integer.get())); out(" ");
    outnum(twice(decimal.get())); out(" ");
    outnum(twice<real>(4)); out("\n");
    return 0;
}
