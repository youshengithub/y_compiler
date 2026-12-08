#include <number_buffer.y>
#include <checked_math.y>
import std.bytes as bytes;
import std.result as result;
import std.text as strings;

#define BIG_RADIX 1000000000
#define BIG_LIMB_DIGITS 9

/// A borrowed, read-only view of a BigInt's current digits.
export class BigView {
    private IntBuffer digits;

    void init(IntBuffer source) { digits=source; }

    private int metadata() const {
        int signed_length=0;
        digits.get(0,&signed_length);
        return signed_length;
    }

    int size() const {
        int count=this.metadata();
        if(count<0) { return 0-count; }
        return count;
    }

    bool is_negative() const { return this.metadata()<0; }

    int sign() const {
        int count=this.metadata();
        if(count<0) { return -1; }
        if(count>0) { return 1; }
        return 0;
    }

    private int digit(int index) const {
        int value=0;
        digits.get(index+1,&value);
        return value;
    }

    int limb(int index) const {
        if(index<0 || index>=this.size()) { return 0; }
        return this.digit(index);
    }

    int compare_magnitude(BigView other) const {
        int length=this.size();
        int other_length=other.size();
        if(length<other_length) { return -1; }
        if(length>other_length) { return 1; }
        for(int index=length-1;index>=0;index--) {
            int left=this.digit(index);
            int right=other.digit(index);
            if(left<right) { return -1; }
            if(left>right) { return 1; }
        }
        return 0;
    }

    result::Result<int> to_int() const {
        // Accumulate negatively to preserve the signed minimum.
        int value=0;
        for(int index=this.size()-1;index>=0;index--) {
            if(!checked::multiply(value,BIG_RADIX,&value) || !checked::subtract(value,this.digit(index),&value)) {
                return result::err_with<int>(-1, "big integer is outside the signed 64-bit range");
            }
        }
        if(!this.is_negative() && !checked::subtract(0,value,&value)) {
            return result::err_with<int>(-1, "big integer is outside the signed 64-bit range");
        }
        return result::ok(value);
    }
};

/// An owning integer with dynamically allocated decimal limbs.
export class BigInt {
    private IntBuffer limbs;
    private int length;
    private bool negative;

    int sign() const {
        if(length==0) { return 0; }
        if(negative) { return -1; }
        return 1;
    }

    borrow BigView view() const { return BigView(limbs); }

    private int size() const { return length; }

    private void set_length(int count) { length=count; }

    private void set_negative(bool minus) { negative=minus; }

    private void set_limb(int index, int digit) { limbs.set(index+1,digit); }

    // Store length and sign with the digits, so existing views of this buffer
    // observe a coherent value after a successful replacement.
    private void publish() {
        int metadata=(negative)?0-length:length;
        limbs.set(0,metadata);
    }

    private result::Status reserve(int count) {
        if(limbs.open(count+1)!=0 || limbs.resize(count+1)!=0) {
            return result::failure_with(-1, "big integer exceeds available storage");
        }
        return result::success();
    }

    private void trim() {
        while(length>0 && this.limb(length-1)==0) { length--; }
        if(length==0) { negative=false; }
        this.publish();
    }

    private int limb(int index) const {
        if(index<0 || index>=length) { return 0; }
        int value=0;
        limbs.get(index+1,&value);
        return value;
    }

    private int compare_magnitude(BigView other) const {
        return this.view().compare_magnitude(other);
    }

    result::Result<int> to_int() const { return this.view().to_int(); }

    int compare(BigView other) const {
        if(this.sign()!=other.sign()) {
            if(this.sign()<other.sign()) { return -1; }
            return 1;
        }
        int order=this.compare_magnitude(other);
        if(negative) { return 0-order; }
        return order;
    }

    result::Status set_from_int(int source) {
        if(limbs.length()<0) {
            this.reserve(3)?;
        } elif(limbs.resize(4)!=0) {
            return result::failure_with(-1, "big integer exceeds available storage");
        }
        length=0;
        negative=source<0;
        int remainder=source;
        if(source>0) { remainder=0-source; }
        while(remainder!=0) {
            int digit=(0-(remainder%BIG_RADIX))%BIG_RADIX;
            this.set_limb(length,digit);
            length++;
            remainder=(remainder+digit)/BIG_RADIX;
        }
        this.publish();
        return result::success();
    }

    result::Status set_from_decimal(text source) {
        int count=len(source);
        if(count==0) { return result::failure_with(-1, "empty big integer text"); }
        int start=0;
        bool minus=false;
        if(source[0]=="-" || source[0]=="+") {
            minus=source[0]=="-";
            start=1;
        }
        if(start==count) { return result::failure_with(-1, "big integer requires decimal digits"); }
        for(auto index,auto point in source) {
            if(index>=start && (point<'0' || point>'9')) {
                return result::failure_with(-1, "invalid digit in big integer");
            }
        }
        int width=(count-start+BIG_LIMB_DIGITS-1)/BIG_LIMB_DIGITS;
        if(limbs.length()<0) {
            this.reserve(width)?;
        } else {
            if(limbs.resize(width+1)!=0) { return result::failure_with(-1, "big integer exceeds available storage"); }
        }
        length=width;
        negative=minus;
        int digit=0;
        for(auto index,auto point in source) {
            if(index<start) { continue; }
            digit=digit*10+point-'0';
            int remaining=count-index-1;
            if(remaining%BIG_LIMB_DIGITS==0) {
                this.set_limb(remaining/BIG_LIMB_DIGITS,digit);
                digit=0;
            }
        }
        this.trim();
        return result::success();
    }

    result::Result<BigInt> add(BigView other) const {
        return this.combine(other,false);
    }

    result::Result<BigInt> subtract(BigView other) const {
        return this.combine(other,true);
    }

    private result::Result<BigInt> combine(BigView other, bool subtracting) const {
        bool other_negative=other.is_negative();
        if(subtracting) { other_negative=!other_negative; }
        int width=length;
        if(other.size()>width) { width=other.size(); }
        using auto output=BigInt();
        output.reserve(width+1)?;
        output.set_length(width+1);
        int carry=0;
        bool subtract_magnitudes=negative!=other_negative;
        bool right_larger=subtract_magnitudes && this.compare_magnitude(other)<0;
        output.set_negative(negative);
        if(right_larger) { output.set_negative(other_negative); }
        for(int index=0;index<width;index++) {
            int first=this.limb(index);
            int second=other.limb(index);
            int value=first+second+carry;
            if(subtract_magnitudes) {
                if(right_larger) { value=second-first+carry; }
                else { value=first-second+carry; }
            }
            output.set_limb(index,value%BIG_RADIX);
            carry=value/BIG_RADIX;
        }
        output.set_limb(width,carry);
        output.trim();
        return move(output);
    }

    result::Result<BigInt> multiply(BigView other) const {
        using auto output=BigInt();
        int right_length=other.size();
        int width=length+right_length;
        if(length==0 || right_length==0) { return move(output); }
        output.reserve(width)?;
        output.set_length(width);
        output.set_negative(negative!=other.is_negative());
        for(int i=0;i<length;i++) {
            int first=this.limb(i);
            int carry=0;
            for(int j=0;j<right_length;j++) {
                int value=output.limb(i+j)+first*other.limb(j)+carry;
                output.set_limb(i+j,value%BIG_RADIX);
                carry=value/BIG_RADIX;
            }
            output.set_limb(i+right_length,carry);
        }
        output.trim();
        return move(output);
    }

    private void scale_magnitude(BigView value, int multiplier) {
        int count=value.size();
        length=count+1;
        int carry=0;
        for(int index=0;index<count;index++) {
            int product=value.limb(index)*multiplier+carry;
            this.set_limb(index,product%BIG_RADIX);
            carry=product/BIG_RADIX;
        }
        this.set_limb(count,carry);
        this.trim();
    }

    private void subtract_magnitude(BigView other) {
        int carry=0;
        for(int index=0;index<length;index++) {
            int value=this.limb(index)-other.limb(index)+carry;
            this.set_limb(index,value%BIG_RADIX);
            carry=value/BIG_RADIX;
        }
        this.trim();
    }

    result::Result<BigInt> divide(BigView divisor) const {
        return this.division(divisor,false);
    }

    result::Result<BigInt> remainder(BigView divisor) const {
        return this.division(divisor,true);
    }

    private result::Result<BigInt> division(BigView divisor, bool return_remainder) const {
        if(divisor.size()==0) { return result::err_with<BigInt>(-2, "big integer division by zero"); }
        using auto quotient=BigInt();
        using auto remainder=BigInt();
        using auto scaled=BigInt();
        quotient.reserve(length)?;
        quotient.set_length(length);
        remainder.reserve(divisor.size()+1)?;
        scaled.reserve(divisor.size()+1)?;
        for(int index=length-1;index>=0;index--) {
            for(int slot=remainder.size();slot>0;slot--) {
                remainder.set_limb(slot,remainder.limb(slot-1));
            }
            remainder.set_limb(0,this.limb(index));
            remainder.set_length(remainder.size()+1);
            remainder.trim();
            int low=0;
            int high=BIG_RADIX;
            while(high-low>1) {
                int middle=(low+high)/2;
                scaled.scale_magnitude(divisor,middle);
                if(remainder.compare_magnitude(scaled.view())<0) { high=middle; }
                else { low=middle; }
            }
            scaled.scale_magnitude(divisor,low);
            remainder.subtract_magnitude(scaled.view());
            quotient.set_limb(index,low);
        }
        if(return_remainder) {
            remainder.set_negative(negative);
            remainder.trim();
            return move(remainder);
        }
        quotient.set_negative(negative!=divisor.is_negative());
        quotient.trim();
        return move(quotient);
    }

    result::Result<strings::OwnedText> format() const {
        if(length==0) { return strings::decimal(0); }
        int top=this.limb(length-1);
        int top_digits=1;
        while(top>=10) { top/=10; top_digits++; }
        int count=(length-1)*BIG_LIMB_DIGITS+top_digits;
        if(negative) { count++; }
        using auto buffer=bytes::allocate(count)?;
        auto span=buffer.view();
        int position=count;
        for(int index=0;index<length;index++) {
            int digit=this.limb(index);
            int columns=BIG_LIMB_DIGITS;
            if(index==length-1) { columns=top_digits; }
            for(int place=0;place<columns;place++) {
                position--;
                span.set(position,'0'+digit%10)?;
                digit/=10;
            }
        }
        if(negative) { span.set(0,'-')?; }
        return strings::from_utf8(span);
    }

    void close() {
        limbs.close();
        length=0;
        negative=false;
    }
};

/// Parse a signed decimal integer. Use using auto to own the result.
export result::Result<BigInt> parse(text source) {
    using auto value=BigInt();
    value.set_from_decimal(source)?;
    return move(value);
}

/// Convert a signed 64-bit integer without going through text.
export result::Result<BigInt> from_int(int source) {
    using auto value=BigInt();
    value.set_from_int(source)?;
    return move(value);
}
