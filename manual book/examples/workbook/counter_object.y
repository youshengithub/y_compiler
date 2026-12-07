
class Counter {
    private int value;
    private int limit = 10;

    void init(int start) {
        value = start;
    }
    void increase(int step) {
        if (value + step <= limit) {
            value += step;
        }
    }
    int reading() const {
        return this.value;
    }
};

int main() {
    auto counter = Counter(4);
    counter.increase(3);
    counter.increase(9);
    outnum(counter.reading()); out("\n");
    return 0;
}
