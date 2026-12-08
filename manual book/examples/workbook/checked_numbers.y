
#include <checked_math.y>

int main() {
    int result = 10;
    int multiplied = checked::multiply(6, 7, &result);
    outnum(multiplied); out(" ");
    outnum(result); out("\n");

    int increased = checked::add(9223372036854775807, 1, &result);
    outnum(increased); out(" ");
    outnum(result); out("\n");

    int divisor = checked::gcd(42, 30, &result);
    outnum(divisor); out(" ");
    outnum(result); out("\n");
    return 0;
}
