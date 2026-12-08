
import cmath;
import cppmath;
import std.result as r;

int main() {
    for (int step = 0; step < 3; step++) {
        int value = 21;
        int divisor = 2;
        if (step == 1) { value = -21; }
        if (step == 2) { divisor = 0; }
        try {
            int doubled = cmath::twice(value)?;
            int answer = cppmath::share(doubled, divisor)?;
            outnum(answer);
        } catch (r::Error error) {
            out("error ");
            outnum(error.code);
        }
        out("\n");
    }
    return 0;
}
