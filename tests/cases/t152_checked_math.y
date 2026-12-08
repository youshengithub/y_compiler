#include <checked_math.y>
int result=17;
outnum(checked::add(9223372036854775807,1,&result));out(32);outnum(result);out(32);
outnum(checked::subtract(-9223372036854775808,1,&result));out(32);outnum(result);out(32);
outnum(checked::multiply(-4611686018427387904,2,&result));out(32);outnum(result);out(32);
outnum(checked::divide(result,-1,&result));out(32);outnum(result);out(32);
outnum(checked::divide(-9,2,&result));out(32);outnum(result);out(32);
outnum(checked::power(-2,63,&result));out(32);outnum(result);out(32);
outnum(checked::power(2,63,&result));out(32);outnum(result);out(32);
outnum(checked::factorial(20,&result));out(32);outnum(result);out(32);
outnum(checked::gcd(-42,30,&result));out(32);outnum(result);out(32);
outnum(checked::lcm(-9,6,&result));out(32);outnum(result);
