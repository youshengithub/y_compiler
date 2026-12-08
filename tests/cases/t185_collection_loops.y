import std.collections as c;
import std.result as r;

r::Status main() {
    using auto numbers = c::list([1.25, 2.5, 3.75])?;
    using auto counts = c::dict([c::pair(u8"梨", 2)])?;
    outnum(len(numbers)); out(" "); outnum(len(counts)); out(" ");
    real total = 0;
    for (auto index, auto value in numbers) {
        if (index == 1) { continue; }
        total += value;
    }
    outnum(total); out(" ");

    for (auto numbers in numbers) {
        outnum(numbers); out(" ");
    }

    int visited = 0;
    for (auto value in numbers) {
        visited += 1;
        numbers.clear();
    }
    outnum(visited); out(" "); outnum(len(numbers)); out(" ");
    for (auto value in numbers) { outnum(99); }
    counts.set("苹果", 0)?;
    outnum(len(counts));
    return r::success();
}
