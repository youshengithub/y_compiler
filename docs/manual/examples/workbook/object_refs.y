
class Reading {
    int value;

    void init(int start) {
        value = start;
    }
    int read() const {
        return value;
    }
};

int changed_copy(Reading reading) {
    reading.value += 10;
    return reading.read();
}

void change_original(ref Reading reading) {
    reading.value += 20;
}

int observe(const ref Reading reading) {
    return reading.read();
}

int main() {
    auto reading = Reading(2);
    outnum(changed_copy(reading)); out(" ");
    outnum(observe(reading)); out(" ");
    change_original(&reading);
    outnum(observe(reading)); out("\n");
    return 0;
}
