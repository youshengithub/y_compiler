int evaluations;

T seed<T>() {
    evaluations++;
    T item = 9;
    return item;
}

int read(int value, int offset) {
    return value + offset;
}

real read(real value, text unit) {
    return value / 2;
}

int identity(int value) {
    return value;
}

int identity(int value, int bias = 100) {
    return value + bias;
}

class Reader {
    int read(int value, int offset) const {
        return value + offset;
    }

    real read(real value, text unit) const {
        return value / 2;
    }
};

int main() {
    Reader reader;
    outnum(read(seed(), "ms")); out(" ");
    outnum(read(unit="ms", value=seed())); out(" ");
    outnum(read(seed(), 1)); out(" ");
    outnum(reader.read(seed(), "ms")); out(" ");
    outnum(identity(seed())); out(" ");
    outnum(evaluations);
    return 0;
}
