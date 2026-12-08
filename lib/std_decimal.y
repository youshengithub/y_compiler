#include <decimal.y>
#include <checked_math.y>
import std.bigint as bigint;
import std.bytes as bytes;
import std.result as result;
import std.text as strings;

/// A checked signed coefficient with an explicit scale from 0 to 18.
export class Decimal {
    private int coefficient;
    private int places;

    int units() const { return coefficient; }
    int scale() const { return places; }

    result::Status set_units(int units, int scale) {
        if(scale<0 || scale>18) { return result::failure_with(-1, "decimal scale must be in 0..18"); }
        coefficient=units;
        places=scale;
        return result::success();
    }

    result::Result<Decimal> quantize(int scale, int rounding=0) const {
        if(scale<0 || scale>18 || rounding<0 || rounding>3) {
            return result::err_with<Decimal>(-1, "invalid decimal scale or rounding");
        }
        auto output=Decimal();
        output.places=scale;
        if(scale>=places) {
            int factor=1;
            checked::power(10,scale-places,&factor);
            int value=0;
            if(!checked::multiply(coefficient,factor,&value)) { return overflow(); }
            output.coefficient=value;
        } else {
            int factor=1;
            checked::power(10,places-scale,&factor);
            output.coefficient=rounded(coefficient,factor,rounding);
        }
        return result::ok(output);
    }

    result::Result<Decimal> add(Decimal other) const {
        return this.combine(other,false);
    }

    result::Result<Decimal> subtract(Decimal other) const {
        return this.combine(other,true);
    }

    private result::Result<Decimal> combine(Decimal other, bool subtracting) const {
        int common=places;
        if(other.places>common) { common=other.places; }
        int left=0;
        int right=0;
        int value=0;
        if(scale_integer(coefficient,common-places,&left) && scale_integer(other.coefficient,common-other.places,&right)) {
            bool fits=false;
            if(subtracting) { fits=checked::subtract(left,right,&value)!=0; }
            else { fits=checked::add(left,right,&value)!=0; }
            if(!fits) { return overflow(); }
            return from_units(value,common);
        }
        using auto wide_left=scaled_big(coefficient,common-places)?;
        using auto wide_right=scaled_big(other.coefficient,common-other.places)?;
        if(subtracting) {
            using auto total=wide_left.subtract(wide_right.view())?;
            return from_wide(total.view(),common);
        }
        using auto total=wide_left.add(wide_right.view())?;
        return from_wide(total.view(),common);
    }

    result::Result<Decimal> multiply(Decimal other, int scale, int rounding=0) const {
        if(scale<0 || scale>18 || rounding<0 || rounding>3) {
            return result::err_with<Decimal>(-1, "invalid decimal scale or rounding");
        }
        int value=0;
        int shift=places+other.places-scale;
        if(checked::multiply(coefficient,other.coefficient,&value)) {
            if(shift<=0) {
                if(!scale_integer(value,0-shift,&value)) { return overflow(); }
                return from_units(value,scale);
            }
            if(shift<=18) {
                int factor=1;
                checked::power(10,shift,&factor);
                return from_units(rounded(value,factor,rounding),scale);
            }
            if(value==0) { return from_units(0,scale); }
        } elif(shift<=0) { return overflow(); }

        using auto left=bigint::from_int(coefficient)?;
        using auto right=bigint::from_int(other.coefficient)?;
        using auto product=left.multiply(right.view())?;
        using auto factor=scaled_big(1,shift)?;
        using auto quotient=product.divide(factor.view())?;
        using auto remainder=product.remainder(factor.view())?;
        using auto doubled=remainder.add(remainder.view())?;
        return finish_ratio(quotient.view(),doubled.view(),factor.view(),product.sign()<0,scale,rounding);
    }

    result::Result<Decimal> divide(Decimal divisor, int scale, int rounding=0) const {
        if(divisor.coefficient==0) { return result::err_with<Decimal>(-2, "decimal division by zero"); }
        if(scale<0 || scale>18 || rounding<0 || rounding>3) {
            return result::err_with<Decimal>(-1, "invalid decimal scale or rounding");
        }
        if(coefficient==0) { return from_units(0,scale); }
        int shift=scale+divisor.places-places;
        int numerator_shift=(shift>0)?shift:0;
        int denominator_shift=(shift<0)?0-shift:0;
        int numerator=coefficient;
        int denominator=divisor.coefficient;
        bool negative=(coefficient<0)!=(divisor.coefficient<0);
        bool normalized=denominator>0;
        if(!normalized) {
            normalized=checked::subtract(0,numerator,&numerator)!=0
                       && checked::subtract(0,denominator,&denominator)!=0;
        }
        if(normalized && scale_integer(numerator,numerator_shift,&numerator)
           && scale_integer(denominator,denominator_shift,&denominator)) {
            return from_units(rounded(numerator,denominator,rounding),scale);
        }

        using auto wide_numerator=scaled_big(coefficient,numerator_shift)?;
        using auto wide_denominator=scaled_big(divisor.coefficient,denominator_shift)?;
        using auto quotient=wide_numerator.divide(wide_denominator.view())?;
        using auto remainder=wide_numerator.remainder(wide_denominator.view())?;
        using auto doubled=remainder.add(remainder.view())?;
        return finish_ratio(quotient.view(),doubled.view(),wide_denominator.view(),negative,scale,rounding);
    }

    result::Result<strings::OwnedText> format() const {
        int characters[24];
        int count=format_fixed(coefficient,places,characters,len(characters));
        if(count<0) { return result::err_with<strings::OwnedText>(-1, "could not format decimal"); }
        using auto buffer=bytes::allocate(count)?;
        auto span=buffer.view();
        for(int index=0;index<count;index++) { span.set(index,characters[index])?; }
        return strings::from_utf8(span);
    }
};

result::Result<Decimal> overflow() {
    return result::err_with<Decimal>(-1, "decimal coefficient is out of range");
}

result::Result<Decimal> from_wide(bigint::BigView value, int scale) {
    auto units=value.to_int();
    if(!units.is_ok()) { return overflow(); }
    return from_units(units.value(),scale);
}

bool scale_integer(int coefficient, int shift, ref int output) {
    if(coefficient==0 || shift==0) {
        output=coefficient;
        return true;
    }
    int factor=0;
    return checked::power(10,shift,&factor)!=0 && checked::multiply(coefficient,factor,&output)!=0;
}

result::Result<bigint::BigInt> scaled_big(int coefficient, int shift) {
    using auto value=bigint::from_int(coefficient)?;
    if(shift==0 || coefficient==0) { return move(value); }
    // Decimal scale arithmetic needs at most 36 powers of ten.
    text powers="1000000000000000000000000000000000000";
    using auto factor=bigint::parse(powers[:shift+1])?;
    return value.multiply(factor.view());
}

result::Result<Decimal> finish_ratio(bigint::BigView quotient, bigint::BigView twice_remainder,
                                    bigint::BigView denominator, bool negative, int scale, int rounding) {
    auto units=quotient.to_int();
    if(!units.is_ok()) { return overflow(); }
    int value=units.value();
    if(twice_remainder.sign()==0 || rounding==3) { return from_units(value,scale); }
    int comparison=twice_remainder.compare_magnitude(denominator);
    bool increment=(rounding==1 && negative) || (rounding==2 && !negative)
                  || (rounding==0 && (comparison>0 || (comparison==0 && value%2!=0)));
    if(increment) {
        int step=(negative)?-1:1;
        if(!checked::add(value,step,&value)) { return overflow(); }
    }
    return from_units(value,scale);
}

int rounded(int numerator, int positive_denominator, int rounding) {
    int floor=numerator/positive_denominator;
    int remainder=numerator%positive_denominator;
    if(remainder==0 || rounding==1) { return floor; }
    if(rounding==2 || (rounding==3 && numerator<0)) { return floor+1; }
    if(rounding==3) { return floor; }
    int complement=positive_denominator-remainder;
    if(remainder>complement || (remainder==complement && floor%2!=0)) { return floor+1; }
    return floor;
}

export result::Result<Decimal> from_units(int units, int scale) {
    auto value=Decimal();
    value.set_units(units,scale)?;
    return result::ok(value);
}

/// Parse exactly at the requested scale.
export result::Result<Decimal> parse(text source, int scale) {
    int count=len(source);
    if(count<1 || count>4096 || scale<0 || scale>18) {
        return result::err_with<Decimal>(-1, "invalid decimal text or scale");
    }
    int characters[4096];
    for(auto index,auto point in source) { characters[index]=point; }
    int coefficient[1];
    if(parse_fixed(characters,count,scale,coefficient)==0) {
        return result::err_with<Decimal>(-1, "decimal text cannot be represented at this scale");
    }
    return from_units(coefficient[0],scale);
}
