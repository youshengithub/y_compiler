
import std.iter as iter;

int width<N:int>(const ref int values[N]) {
    return N;
}

int main() {
    auto values = [2, 3, 5];
    int result = 0;
    for (auto index in iter::range(width(&values))) {
        result += values[index];
    }
    outnum(result); out("\n");
    return 0;
}
