import std.math as math;
import std.result as result;

result::Status main() {
    outnum(math::checked_add(20, 22)?); out(" ");
    outnum(math::checked_add(9223372036854775806, 1)?); out(" ");
    outnum(math::checked_subtract(-9223372036854775807, 1)?); out(" ");
    outnum(math::checked_multiply(-7, 6)?); out(" ");
    outnum(math::checked_divide(-7, 2)?); out(" ");
    outnum(math::checked_add(9223372036854775807, 1).error().code); out(" ");
    outnum(math::checked_subtract(-9223372036854775808, 1).error().code); out(" ");
    outnum(math::checked_multiply(-9223372036854775808, -1).error().code); out(" ");
    try {
        math::checked_divide(-9223372036854775808, -1)?;
        return result::failure(1);
    } catch (result::Error error) {
        outnum(error.code); out(" ");
    }
    outnum(math::checked_divide(5, 0).error().code);
    return result::success();
}
