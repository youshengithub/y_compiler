import std.io as io;
import std.iter as iter;
import std.option as option;
import std.result as result;

namespace stats {
    class Meter<T> {
        private T current;

        void init(T initial) {
            current = initial;
        }

        void add(T step) {
            current += step;
        }

        T reading() const {
            return current;
        }
    };

    auto area(auto width, auto height = 2) {
        return width * height;
    }
}

int width<N:int>(const ref int sample[N]) {
    return N;
}

result::Result<T> initial<T>() {
    T value;
    value = 42;
    return result::ok(value);
}

int fallback() {
    return 17;
}

result::Status main() {
    auto meter = stats::Meter<int>(0);
    for (auto step in iter::range(1, 6)) {
        meter.add(step);
    }

    int samples[3];
    for (auto index, ref sample in samples) {
        sample = index * index;
    }

    int answer = initial()?;
    auto optional = option::some(answer);
    auto empty = option::none<int>();
    auto measure = stats::area(height=3, width=2.5);
    io::print_format("Sum={sum}; width={}; area={area}\n",
        width(&samples), sum=meter.reading(), area=measure)?;
    io::print_format("Some={some}; default={fallback}\n",
        some=optional.value_or_else(&fallback),
        fallback=empty.value_or_else(&fallback))?;
    return result::success();
}
