int calibrate(int value) { return value+10; }
real calibrate(real value) { return value+0.25; }

auto measure(auto input=1.5, auto reading=calibrate(input)) {
    return reading;
}

int main() {
    println(measure());
    println(measure(input=7));
    println(measure(reading=13));
    return 0;
}
