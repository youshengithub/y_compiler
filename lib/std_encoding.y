#include <base64.y>
#include <url_codec.y>
import std.bytes as bytes;
import std.result as result;
import std.text as strings;

// Divisible by the Base64 input and output group sizes.
#define ENCODING_CHUNK 768

result::Result<strings::OwnedText> encode_binary(bytes::Span source,bool use_hex,bool uppercase) {
    int length=source.size();
    int size=(use_hex)?length*2:((length+2)/3)*4;
    if(size>bytes::max_size()) {
        return result::err_with<strings::OwnedText>(-1, "encoded data exceeds the byte limit");
    }
    using auto output=bytes::with_capacity(size)?;
    int input[ENCODING_CHUNK];
    const int encoded_capacity=ENCODING_CHUNK*2+1;
    int encoded[encoded_capacity];
    if(length==0) { source.read_into(input[:0])?; }
    for(int start=0;start<length;start+=ENCODING_CHUNK) {
        int count=(length-start<ENCODING_CHUNK)?length-start:ENCODING_CHUNK;
        source.read_into(input[:count],start)?;
        int written=(use_hex)?hex_encode(input,count,encoded,len(encoded)):base64_encode(input,count,encoded,len(encoded));
        if(written<0) {
            return result::err_with<strings::OwnedText>(written, "could not encode the byte block");
        }
        if(uppercase) {
            for(int index=0;index<written;index++) {
                if(encoded[index]>='a' && encoded[index]<='f') { encoded[index]-=32; }
            }
        }
        output.append(encoded[:written])?;
    }
    return strings::from_utf8(output.view());
}

result::Result<bytes::Buffer> decode_binary(text source,bool use_hex) {
    int length=strings::byte_size(source);
    int quantum=(use_hex)?2:4;
    let invalid=(use_hex)?u8"invalid hexadecimal encoding":u8"invalid Base64 encoding";
    if(length%quantum!=0) { return result::err_with<bytes::Buffer>(-1, invalid); }
    using auto input=bytes::with_capacity(length)?;
    input.append_text(source)?;
    int padding=0;
    auto data=input.view();
    if(!use_hex && length>0 && data.get(length-1)?==61) {
        padding=1;
        if(data.get(length-2)?==61) { padding=2; }
    }
    int size=(use_hex)?length/2:(length/4)*3-padding;
    using auto output=bytes::with_capacity(size)?;
    int encoded[ENCODING_CHUNK];
    int decoded[ENCODING_CHUNK];
    for(int start=0;start<length;start+=ENCODING_CHUNK) {
        int count=(length-start<ENCODING_CHUNK)?length-start:ENCODING_CHUNK;
        data.read_into(encoded[:count],start)?;
        int expected=(use_hex)?count/2:(count/4)*3;
        if(start+count==length) { expected-=padding; }
        int written=(use_hex)?hex_decode(encoded,count,decoded,len(decoded)):base64_decode(encoded,count,decoded,len(decoded));
        if(written!=expected) { return result::err_with<bytes::Buffer>(-1, invalid); }
        output.append(decoded[:written])?;
    }
    return move(output);
}

/// Encode a byte span using standard padded Base64.
export result::Result<strings::OwnedText> to_base64(bytes::Span source) {
    return encode_binary(source,false,false);
}

/// Decode Base64, rejecting misplaced padding and nonzero padding bits.
export result::Result<bytes::Buffer> from_base64(text source) {
    return decode_binary(source,false);
}

/// Encode a byte span as hexadecimal, using lowercase by default.
export result::Result<strings::OwnedText> to_hex(bytes::Span source,bool uppercase=false) {
    return encode_binary(source,true,uppercase);
}

/// Decode an even number of hexadecimal characters.
export result::Result<bytes::Buffer> from_hex(text source) {
    return decode_binary(source,true);
}

result::Result<strings::OwnedText> quote_component(text source,bool space_as_plus) {
    using auto input=bytes::with_capacity(strings::byte_size(source))?;
    input.append_text(source)?;
    int length=input.size();
    using auto output=bytes::with_capacity(length)?;
    auto data=input.view();
    int raw[ENCODING_CHUNK];
    const int escaped_capacity=ENCODING_CHUNK*3;
    int escaped[escaped_capacity];
    int hex[17]="0123456789ABCDEF";
    for(int start=0;start<length;start+=ENCODING_CHUNK) {
        int count=(length-start<ENCODING_CHUNK)?length-start:ENCODING_CHUNK;
        data.read_into(raw[:count],start)?;
        int written=0;
        for(int index=0;index<count;index++) {
            int byte=raw[index];
            if(url_unreserved(byte)==1 || (space_as_plus && byte==32)) {
                escaped[written]=(byte==32)?43:byte;
                written++;
            } else {
                escaped[written]=37;
                escaped[written+1]=hex[byte/16];
                escaped[written+2]=hex[byte%16];
                written+=3;
            }
        }
        output.append(escaped[:written])?;
    }
    return strings::from_utf8(output.view());
}

result::Result<strings::OwnedText> unquote_component(text source,bool space_as_plus) {
    using auto output=bytes::with_capacity(strings::byte_size(source))?;
    int decoded[ENCODING_CHUNK];
    int count=0;
    int remaining=0;
    int byte=0;
    for(auto point in source) {
        if(remaining>0) {
            int digit=hex_digit_value(point);
            if(digit<0) { return result::err_with<strings::OwnedText>(-1, "invalid URL percent escape"); }
            byte=byte*16+digit;
            remaining--;
            if(remaining>0) { continue; }
        } else if(point==37) {
            byte=0;
            remaining=2;
            continue;
        } else {
            if(point<1 || point>127) {
                return result::err_with<strings::OwnedText>(-1, "URL component requires ASCII or percent escapes");
            }
            byte=(space_as_plus && point==43)?32:point;
        }
        decoded[count]=byte;
        count++;
        if(count==len(decoded)) {
            output.append(decoded)?;
            count=0;
        }
    }
    if(remaining>0) { return result::err_with<strings::OwnedText>(-1, "incomplete URL percent escape"); }
    output.append(decoded[:count])?;
    return strings::from_utf8(output.view());
}

/// Escape one URL component using its UTF-8 bytes.
export result::Result<strings::OwnedText> url_quote(text source) {
    return quote_component(source,false);
}

/// Decode one URL component. A literal plus remains a plus.
export result::Result<strings::OwnedText> url_unquote(text source) {
    return unquote_component(source,false);
}

/// Escape a URL form value. A space becomes + and a plus becomes %2B.
export result::Result<strings::OwnedText> url_quote_plus(text source) {
    return quote_component(source,true);
}

/// Decode a URL form value. A literal + becomes a space.
export result::Result<strings::OwnedText> url_unquote_plus(text source) {
    return unquote_component(source,true);
}
