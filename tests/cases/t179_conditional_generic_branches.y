import std.result as result;

int calls;

T sample<T>() {
    calls += 1;
    T item = 9;
    return item;
}

T identity<T>(T value) {
    return value;
}

class Factory {
    T item<T>() const {
        T value = 6;
        return value;
    }
};

T[N] series<T,N:int>() {
    T values[N];
    values[N - 1] = 4;
    return values;
}

result::Result<T> lookup<T>() {
    T item = 7;
    return result::ok(item);
}

auto forward(bool enabled) {
    return (enabled) ? sample() : fallback();
}

auto fallback() {
    return 1.5;
}

int main() {
    auto left = (true) ? sample() : 0.5;
    auto right = (false) ? 0.5 : sample();
    auto nested = (true) ? ((false) ? sample() : sample()) : 0.5;
    Factory factory;
    auto method = (false) ? 2.5 : factory.item();
    auto pair = [1.25, 2.5];
    auto values = (true) ? series() : pair;
    real explicit_kind = (true) ? sample<int>() / 2 : 0.5;
    auto from_argument = (true) ? identity(3) / 2 : 0.5;
    real destination = (true) ? sample() / 2 : 1;
    auto derived = forward(true);
    outnum(left + 0.25); out(" "); outnum(right + 0.25); out(" ");
    outnum(nested + 0.25); out(" "); outnum(method / 4); out(" ");
    outnum(values[1] + 0.25); out(" "); outnum(explicit_kind); out(" ");
    outnum(from_argument); out(" "); outnum(destination); out(" ");
    outnum(derived / 2); out(" ");
    try {
        auto found = (true) ? lookup()? : 1.5;
        outnum(found / 2); out(" ");
    } catch (result::Error error) {
        return 1;
    }
    outnum(calls);
    return 0;
}
