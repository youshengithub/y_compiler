
#include <statistics.y>

int main() {
    real values[3] = [1, 2, 3];
    auto start = slice(values, 0, 2);
    outnum(sum_real(values)); out(" ");
    outnum(mean_real(values)); out("\n");
    outnum(variance_real(values, 1)); out(" ");
    outnum(mean_real(start)); out("\n");
    return 0;
}
