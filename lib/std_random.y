import std.option as option;
import std.result as result;

#define RANDOM_MODULUS 2147483647
#define RANDOM_PERIOD 2147483646

/// A reproducible Park–Miller generator for simulation and testing.
export class Random {
    private int state;

    void init(int seed) {
        state=seed%RANDOM_PERIOD;
        if(state<=0) { state+=RANDOM_PERIOD; }
    }

    int next() {
        // Default-initialized generators follow the same sequence as Random(1).
        if(state==0) { state=1; }
        state=state*48271%RANDOM_MODULUS;
        return state;
    }

    result::Result<int> below(int upper) {
        if(upper<1 || upper>RANDOM_PERIOD) {
            return result::err_with<int>(-1, "random bound must be in 1..2147483646");
        }
        int limit=RANDOM_PERIOD-RANDOM_PERIOD%upper;
        int value=this.next()-1;
        while(value>=limit) { value=this.next()-1; }
        return result::ok(value%upper);
    }

    result::Result<T> choice<T:plain>(const T values[]) {
        if(len(values)==0) { return result::err_with<T>(-1, "cannot choose from an empty array"); }
        int index=this.below(len(values))?;
        return result::ok(values[index]);
    }

    result::Status shuffle<T:plain>(T values[]) {
        for(int index=len(values)-1;index>0;index--) {
            int other=this.below(index+1)?;
            T temporary=values[index];
            values[index]=values[other];
            values[other]=temporary;
        }
        return result::success();
    }

    // Fill a separate destination slice with a sample without replacement.
    result::Status sample_into<T:plain>(const T source[], T destination[]) {
        if(len(destination)>len(source)) {
            return result::failure_with(-1, "sample length exceeds the source length");
        }
        int written=0;
        for(int index=0;written<len(destination);index++) {
            int draw=this.below(len(source)-index)?;
            if(draw<len(destination)-written) {
                destination[written]=source[index];
                written++;
            }
        }
        return result::success();
    }
};

#define RANDOM_WORD_BASE 4294967296
#define RANDOM_SIGNED_MAX 9223372036854775807

int wrap_add64(int left,int right) {
    int low=left%RANDOM_WORD_BASE+right%RANDOM_WORD_BASE;
    int high=(left/RANDOM_WORD_BASE+right/RANDOM_WORD_BASE+low/RANDOM_WORD_BASE)%RANDOM_WORD_BASE;
    if(high>=2147483648) { high-=RANDOM_WORD_BASE; }
    return high*RANDOM_WORD_BASE+low%RANDOM_WORD_BASE;
}

int wrap_multiply64(int left,int right) {
    // Four 16-bit limbs keep each intermediate within Y's checked int range.
    int a[4];
    int b[4];
    for(int index=0;index<4;index++) {
        a[index]=left%65536;
        b[index]=right%65536;
        left/=65536;
        right/=65536;
    }
    int limbs[4];
    int carry=0;
    for(int column=0;column<4;column++) {
        int total=carry;
        for(int index=0;index<=column;index++) { total+=a[index]*b[column-index]; }
        limbs[column]=total%65536;
        carry=total/65536;
    }
    int value=limbs[3];
    if(value>=32768) { value-=65536; }
    for(int index=2;index>=0;index--) { value=value*65536+limbs[index]; }
    return value;
}

int unsigned_high(int value,int divisor) {
    return (value/divisor)&(RANDOM_SIGNED_MAX/(divisor/2));
}

/// A reproducible SplitMix64 generator for simulation and testing.
export class Random64 {
    private int state;

    void init(int seed=0) { state=seed; }

    int next() {
        // Constants are the signed representations of the SplitMix64 bit patterns.
        state=wrap_add64(state,-7046029254386353131);
        int bits=wrap_multiply64(state^unsigned_high(state,1073741824),-4658895280553007687);
        bits=wrap_multiply64(bits^unsigned_high(bits,134217728),-7723592293110705685);
        return bits^unsigned_high(bits,2147483648);
    }

    result::Result<int> below(int upper) {
        if(upper<=0) { return result::err_with<int>(-1,"random bound must be positive"); }
        int limit=RANDOM_SIGNED_MAX-(RANDOM_SIGNED_MAX%upper+1)%upper;
        int value=this.next()&RANDOM_SIGNED_MAX;
        while(value>limit) { value=this.next()&RANDOM_SIGNED_MAX; }
        return result::ok(value%upper);
    }

    result::Result<int> randint(int first,int last) {
        if(first>last) { return result::err_with<int>(-1,"integer range is reversed"); }
        if(first==last) { return result::ok(first); }
        if(first<=0 && last>=RANDOM_SIGNED_MAX+first) {
            int value=this.next();
            while(value<first || value>last) { value=this.next(); }
            return result::ok(value);
        }
        return result::ok(first+this.below(last-first+1)?);
    }

    real unit() {
        return unsigned_high(this.next(),2048)/9007199254740992.0;
    }
};
