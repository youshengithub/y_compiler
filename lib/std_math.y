#include <checked_math.y>
import std.option as option;
import std.result as result;

export T sum<T:numeric=int>(const T values[]) {
    T total=0;
    for(auto value in values) { total+=value; }
    return total;
}

option::Option<T> extremum<T:numeric>(const T values[], bool smallest) {
    if(len(values)==0) { return option::none<T>(); }
    T selected=values[0];
    for(int index=1;index<len(values);index++) {
        T value=values[index];
        if((smallest && value<selected) || (!smallest && value>selected)) { selected=value; }
    }
    return option::some(selected);
}

export option::Option<T> min<T:numeric=int>(const T values[]) {
    return extremum(values, true);
}

export option::Option<T> max<T:numeric=int>(const T values[]) {
    return extremum(values, false);
}

result::Result<int> overflow() {
    return result::err_with<int>(-1, "integer result is out of range");
}

export result::Result<int> checked_add(int left, int right) {
    int value;
    if(!checked::add(left, right, &value)) { return overflow(); }
    return result::ok(value);
}

export result::Result<int> checked_subtract(int left, int right) {
    int value;
    if(!checked::subtract(left, right, &value)) { return overflow(); }
    return result::ok(value);
}

export result::Result<int> checked_multiply(int left, int right) {
    int value;
    if(!checked::multiply(left, right, &value)) { return overflow(); }
    return result::ok(value);
}

export result::Result<int> checked_divide(int left, int right) {
    if(right==0) { return result::err_with<int>(-2, "integer division by zero"); }
    int value;
    if(!checked::divide(left, right, &value)) { return overflow(); }
    return result::ok(value);
}

export result::Result<int> checked_modulo(int left, int right) {
    if(right==0) { return result::err_with<int>(-2, "integer division by zero"); }
    return result::ok(left%right);
}

export result::Result<int> checked_power(int base, int exponent) {
    if(exponent<0) { return result::err_with<int>(-3, "integer exponent must be nonnegative"); }
    int value;
    if(!checked::power(base, exponent, &value)) { return overflow(); }
    return result::ok(value);
}

export result::Result<int> checked_factorial(int number) {
    if(number<0) { return result::err_with<int>(-3, "factorial requires a nonnegative integer"); }
    int value;
    if(!checked::factorial(number, &value)) { return overflow(); }
    return result::ok(value);
}

export result::Result<int> checked_gcd(int left, int right) {
    int value;
    if(!checked::gcd(left, right, &value)) { return overflow(); }
    return result::ok(value);
}

export result::Result<int> checked_lcm(int left, int right) {
    int value;
    if(!checked::lcm(left, right, &value)) { return overflow(); }
    return result::ok(value);
}
