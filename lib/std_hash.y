import std.bytes as bytes;
import std.encoding as encoding;
import std.result as result;
import std.text as strings;

// SHA-256 initialization and round constants from FIPS 180-4, sections 5.3.3 and 4.2.2.
int initial_words[8]=[
    0x6a09e667,0xbb67ae85,0x3c6ef372,0xa54ff53a,
    0x510e527f,0x9b05688c,0x1f83d9ab,0x5be0cd19,
];
int round_constants[64]=[
    0x428a2f98,0x71374491,0xb5c0fbcf,0xe9b5dba5,0x3956c25b,0x59f111f1,0x923f82a4,0xab1c5ed5,
    0xd807aa98,0x12835b01,0x243185be,0x550c7dc3,0x72be5d74,0x80deb1fe,0x9bdc06a7,0xc19bf174,
    0xe49b69c1,0xefbe4786,0x0fc19dc6,0x240ca1cc,0x2de92c6f,0x4a7484aa,0x5cb0a9dc,0x76f988da,
    0x983e5152,0xa831c66d,0xb00327c8,0xbf597fc7,0xc6e00bf3,0xd5a79147,0x06ca6351,0x14292967,
    0x27b70a85,0x2e1b2138,0x4d2c6dfc,0x53380d13,0x650a7354,0x766a0abb,0x81c2c92e,0x92722c85,
    0xa2bfe8a1,0xa81a664b,0xc24b8b70,0xc76c51a3,0xd192e819,0xd6990624,0xf40e3585,0x106aa070,
    0x19a4c116,0x1e376c08,0x2748774c,0x34b0bcb5,0x391c0cb3,0x4ed8aa4a,0x5b9cca4f,0x682e6ff3,
    0x748f82ee,0x78a5636f,0x84c87814,0x8cc70208,0x90befffa,0xa4506ceb,0xbef9a3f7,0xc67178f2,
];

// A power-of-two divisor expresses a right shift on a nonnegative 32-bit word.
int rotate_right(int word,int divisor) {
    return (word/divisor) | ((word%divisor)*(0x100000000/divisor));
}

class Sha256State {
    int words[8];
    int pending[64];
    int used;
    int total;
    bool initialized;

    void reset() {
        for(int index=0;index<8;index++) { words[index]=initial_words[index]; }
        used=0;
        total=0;
        initialized=true;
    }

    void compress(const int block[]) {
        int schedule[64];
        for(int index=0;index<16;index++) {
            int start=index*4;
            schedule[index]=((block[start]*256+block[start+1])*256+block[start+2])*256+block[start+3];
        }
        for(int index=16;index<64;index++) {
            int earlier=schedule[index-15];
            int recent=schedule[index-2];
            int low=rotate_right(earlier,128)^rotate_right(earlier,262144)^(earlier/8);
            int high=rotate_right(recent,131072)^rotate_right(recent,524288)^(recent/1024);
            schedule[index]=(schedule[index-16]+low+schedule[index-7]+high)&0xffffffff;
        }
        int a=words[0]; int b=words[1]; int c=words[2]; int d=words[3];
        int e=words[4]; int f=words[5]; int g=words[6]; int h=words[7];
        for(int index=0;index<64;index++) {
            int high=rotate_right(e,64)^rotate_right(e,2048)^rotate_right(e,33554432);
            int choice=g^(e&(f^g));
            int first=h+high+choice+round_constants[index]+schedule[index];
            int low=rotate_right(a,4)^rotate_right(a,8192)^rotate_right(a,4194304);
            int majority=(a&b)^(a&c)^(b&c);
            h=g; g=f; f=e; e=(d+first)&0xffffffff;
            d=c; c=b; b=a; a=(first+low+majority)&0xffffffff;
        }
        words[0]=(words[0]+a)&0xffffffff;
        words[1]=(words[1]+b)&0xffffffff;
        words[2]=(words[2]+c)&0xffffffff;
        words[3]=(words[3]+d)&0xffffffff;
        words[4]=(words[4]+e)&0xffffffff;
        words[5]=(words[5]+f)&0xffffffff;
        words[6]=(words[6]+g)&0xffffffff;
        words[7]=(words[7]+h)&0xffffffff;
    }

    void feed(const int data[]) {
        int position=0;
        while(position<len(data)) {
            if(used==0 && len(data)-position>=64) {
                this.compress(data[position:position+64]);
                position+=64;
            } else {
                pending[used]=data[position];
                position++;
                used++;
                if(used==64) {
                    this.compress(pending);
                    used=0;
                }
            }
        }
        total+=len(data);
    }

    void finish(int output[32]) {
        pending[used]=128;
        used++;
        for(int index=used;index<64;index++) { pending[index]=0; }
        if(used>56) {
            this.compress(pending);
            for(int index=0;index<56;index++) { pending[index]=0; }
        }
        // Encode the full unsigned bit length without multiplying a signed cell by eight.
        pending[63]=(total%32)*8;
        int high=total/32;
        for(int index=62;index>=56;index--) {
            pending[index]=high%256;
            high/=256;
        }
        this.compress(pending);
        for(int index=0;index<8;index++) {
            int word=words[index];
            for(int byte=3;byte>=0;byte--) {
                output[4*index+byte]=word%256;
                word/=256;
            }
        }
    }
};

/// An incremental SHA-256 digest. Copying the object makes an independent branch.
export class Sha256 {
    private Sha256State state;

    void reset() { state.reset(); }

    /// Add bytes while preserving the previous state if the span cannot be read.
    result::Status update(bytes::Span source) {
        if(source.size()>2305843009213693951-state.total) {
            return result::failure_with(-1,"SHA-256 message exceeds its bit length limit");
        }
        auto next=state;
        if(!next.initialized) { next.reset(); }
        int chunk[4096];
        int offset=0;
        while(offset<source.size()) {
            int size=source.size()-offset;
            if(size>len(chunk)) { size=len(chunk); }
            auto portion=chunk[:size];
            source.read_into(portion,offset)?;
            next.feed(portion);
            offset+=size;
        }
        if(source.size()==0) { source.read_into(chunk[:0])?; }
        state=next;
        return result::success();
    }

    /// Add the UTF-8 bytes of a text value.
    result::Status update(text source) {
        using auto encoded=bytes::with_capacity(byte_len(source))?;
        encoded.append_text(source)?;
        return this.update(encoded.view());
    }

    /// Return an independent 32-byte digest without changing the state.
    result::Result<bytes::Buffer> digest() const {
        auto snapshot=state;
        if(!snapshot.initialized) { snapshot.reset(); }
        int output[32];
        snapshot.finish(output);
        using auto value=bytes::with_capacity(len(output))?;
        value.append(output)?;
        return move(value);
    }

    /// Return the lowercase hexadecimal digest, keeping the state open for updates.
    result::Result<strings::OwnedText> hexdigest() const {
        using auto encoded=this.digest()?;
        return encoding::to_hex(encoded.view());
    }
};

export result::Result<strings::OwnedText> sha256(bytes::Span source) {
    auto digest=Sha256();
    digest.update(source)?;
    return digest.hexdigest();
}

export result::Result<strings::OwnedText> sha256(text source) {
    auto digest=Sha256();
    digest.update(source)?;
    return digest.hexdigest();
}
