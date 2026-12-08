int order;

T number<T>(int marker) {
    order = order * 10 + marker;
    T value = 9;
    return value;
}

class Reading<T> {
    T value;
    void init(T initial) { value = initial; }
};

Reading<T> reading<T>() {
    T initial = 5;
    return Reading<T>(initial);
}

T[N] series<T,N:int>() {
    T result[N];
    result[N - 1] = 7;
    return result;
}

int main() {
    auto forward = [number(1) / 2, 1, 2.5];
    auto reverse = [2.5, 1, number(2) / 2];
    auto nested = [[number(3), number(4)], [1.5, 2.5]];
    auto concrete = [number<int>(5) / 2, 1.5];
    real explicit_type[2] = [number(6) / 2, 7];
    auto pair = [1.5, 2.5];
    auto packed = [series(), pair];
    auto readings = [reading(), Reading<real>(2.5)];
    outnum(forward[0]); out(" "); outnum(reverse[2]); out(" ");
    outnum(nested[0][1] / 2); out(" "); outnum(concrete[0]); out(" ");
    outnum(explicit_type[0]); out(" "); outnum(packed[0][1]); out(" ");
    outnum(readings[0].value / 2); out(" "); outnum(order);
    return 0;
}
