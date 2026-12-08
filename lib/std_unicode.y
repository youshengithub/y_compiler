#include <byte_buffer.y>
#include <utf8.y>
import std.bytes as bytes;
import std.result as result;
import std.text as strings;

#embed CaseTable "unicode_case.dat"

#define CASE_LOWER 0
#define CASE_UPPER 1
#define CASE_FOLD 2
#define CASE_SIGNIFICANT 1
#define CASE_IGNORED 2
#define CAPITAL_SIGMA 931

result::Result<int> find_mapping(bytes::Span table,int index,int count,int point) {
    int first=0;
    int last=count;
    while(first<last) {
        int middle=(first+last)/2;
        int row=index+middle*8;
        int key=table.read_u32_le(row)?;
        if(key==point) { return table.read_u32_le(row+4); }
        if(key<point) { first=middle+1; }
        else { last=middle; }
    }
    return result::ok(-1);
}

result::Result<int> case_context(bytes::Span table,int index,int count,int point) {
    if(point<128) {
        if((point>='A' && point<='Z') || (point>='a' && point<='z')) {
            return result::ok(CASE_SIGNIFICANT);
        }
        if(point==39 || point==46 || point==58 || point==94 || point==96) {
            return result::ok(CASE_IGNORED);
        }
        return result::ok(0);
    }
    int first=0;
    int last=count;
    while(first<last) {
        int middle=(first+last)/2;
        int row=index+middle*9;
        int lower=table.read_u32_le(row)?;
        if(point<lower) { last=middle; }
        else {
            int upper=table.read_u32_le(row+4)?;
            if(point<=upper) { return table.get(row+8); }
            first=middle+1;
        }
    }
    return result::ok(0);
}

result::Status append_point(ref ByteBuffer output,bytes::Span table,int mapping_start,int mapping_count,
                           int point,int operation) {
    int encoded[12];
    int length=1;
    if(point<128) {
        if(operation==CASE_UPPER && point>='a' && point<='z') { point-=32; }
        if(operation!=CASE_UPPER && point>='A' && point<='Z') { point+=32; }
        encoded[0]=point;
    } else {
        int position=find_mapping(table,mapping_start,mapping_count,point)?;
        if(position<0) {
            int input[1]=[point];
            length=utf8_encode(input,1,encoded,len(encoded));
        } else {
            length=table.get(position)?;
            for(int index=0;index<length;index++) { encoded[index]=table.get(position+1+index)?; }
        }
    }
    if(length<1 || output.append(encoded,length)!=length) {
        return result::failure_with(-1,"could not grow Unicode text");
    }
    return result::success();
}

result::Status finish_sigma(ref ByteBuffer output,int last_byte) {
    // Normal and final sigma encode as CF 83 and CF 82.
    int ending[1]=[130];
    if(output.write(last_byte,ending,1)!=1) {
        return result::failure_with(-1,"could not update Unicode text");
    }
    return result::success();
}

result::Result<strings::OwnedText> convert(text source,int operation) {
    ByteBuffer output;
    output.init();
    if(output.open(len(source))!=0) {
        return result::err_with<strings::OwnedText>(-1,"could not allocate Unicode text");
    }
    defer output.close();
    auto table=CaseTable;
    int mapping_start=table.read_u32_le(operation*8)?;
    int mapping_count=table.read_u32_le(operation*8+4)?;
    int context_start=table.read_u32_le(24)?;
    int context_count=table.read_u32_le(28)?;
    bool preceding_cased=false;
    int pending_sigma=-1;
    for(auto point in source) {
        if(operation==CASE_LOWER) {
            int context=case_context(table,context_start,context_count,point)?;
            if(context!=CASE_IGNORED) {
                if(pending_sigma>=0 && context!=CASE_SIGNIFICANT) { finish_sigma(&output,pending_sigma)?; }
                pending_sigma=-1;
                if(point==CAPITAL_SIGMA && preceding_cased) { pending_sigma=output.size()+1; }
                preceding_cased=context==CASE_SIGNIFICANT;
            }
        }
        append_point(&output,table,mapping_start,mapping_count,point,operation)?;
    }
    if(pending_sigma>=0) { finish_sigma(&output,pending_sigma)?; }
    return strings::from_utf8(bytes::Span(output.handle,0,output.size()));
}

/// Lowercase text using Unicode default case mappings.
export result::Result<strings::OwnedText> lower(text source) {
    return convert(source,CASE_LOWER);
}

/// Uppercase text using Unicode default case mappings.
export result::Result<strings::OwnedText> upper(text source) {
    return convert(source,CASE_UPPER);
}

/// Produce Unicode's default caseless comparison form.
export result::Result<strings::OwnedText> casefold(text source) {
    return convert(source,CASE_FOLD);
}

#include "unicode_normalization.y"
