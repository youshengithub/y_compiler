#include <checked_math.y>
import std.bytes as bytes;
import std.collections as collections;
import std.result as result;

int width(int code) {
    if(code=='b' || code=='B' || code=='x') { return 1; }
    if(code=='h' || code=='H') { return 2; }
    if(code=='i' || code=='I') { return 4; }
    if(code=='q') { return 8; }
    return 0;
}

bool signed_field(int code) {
    return code=='b' || code=='h' || code=='i' || code=='q';
}

class FormatRun {
    private int digits;
    bool counting;
    int repeat;

    result::Result<bool> read(int code) {
        if(code>='0' && code<='9') {
            int digit=code-'0';
            if(digits>(bytes::max_size()-digit)/10) {
                return result::err_with<bool>(-1, "binary format is too large");
            }
            digits=digits*10+digit;
            counting=true;
            return result::ok(false);
        }
        if(code==32 || (code>=9 && code<=13)) {
            if(counting) {
                return result::err_with<bool>(-1, "binary repeat count must directly precede a field");
            }
            return result::ok(false);
        }
        if(width(code)==0) {
            return result::err_with<bool>(-1, "unsupported integer in binary format");
        }
        repeat=(counting)?digits:1;
        digits=0;
        counting=false;
        return result::ok(true);
    }
};

class Layout {
    int size;
    int values;
    bool little;
};

result::Result<Layout> layout(text format) {
    if(len(format)==0 || (format[0]!="<" && format[0]!=">")) {
        return result::err_with<Layout>(-1, "binary format must start with < or >");
    }
    Layout answer;
    answer.little=format[0]=="<";
    FormatRun run;
    for(auto index,auto code in format) {
        if(index==0) { continue; }
        bool ready=run.read(code)?;
        if(!ready) { continue; }
        int field=width(code);
        if(run.repeat>(bytes::max_size()-answer.size)/field) {
            return result::err_with<Layout>(-1, "binary format is too large");
        }
        answer.size+=field*run.repeat;
        if(code!='x') { answer.values+=run.repeat; }
    }
    if(run.counting) {
        return result::err_with<Layout>(-1, "binary repeat count is missing a field");
    }
    return result::ok(answer);
}

export result::Result<int> size(text format) {
    auto checked=layout(format)?;
    return result::ok(checked.size);
}

result::Status write_value(bytes::Span target,int offset,int cells,bool signed_value,bool little,int value) {
    int limit=1;
    if(cells<8) {
        if(signed_value) {
            checked::power(2,8*cells-1,&limit);
            if(value<0-limit || value>=limit) {
                return result::failure_with(-1, "signed field value does not fit");
            }
        } else {
            checked::power(2,8*cells,&limit);
            if(value<0 || value>=limit) {
                return result::failure_with(-1, "unsigned field value does not fit");
            }
        }
    }
    for(int byte=0;byte<cells;byte++) {
        int slot=(little)?byte:cells-1-byte;
        target.set(offset+slot,value%256)?;
        value/=256;
    }
    return result::success();
}

/// Pack integer fields according to the byte order and format.
export result::Result<bytes::Buffer> pack(text format, const int values[]) {
    auto fields=layout(format)?;
    if(len(values)!=fields.values) {
        return result::err_with<bytes::Buffer>(-1, "binary format and value count differ");
    }
    using auto output=bytes::allocate(fields.size)?;
    auto target=output.view();
    int offset=0;
    int value_index=0;
    FormatRun run;
    for(auto index,auto code in format) {
        if(index==0) { continue; }
        bool ready=run.read(code)?;
        if(!ready) { continue; }
        if(code=='x') {
            offset+=run.repeat;
            continue;
        }
        int cells=width(code);
        bool signed_value=signed_field(code);
        for(int field=0;field<run.repeat;field++) {
            write_value(target,offset,cells,signed_value,fields.little,values[value_index])?;
            value_index++;
            offset+=cells;
        }
    }
    return move(output);
}

/// Pack a format that contains no integer values.
export result::Result<bytes::Buffer> pack(text format) {
    int unused[1];
    return pack(format,unused[:0]);
}

/// Decode all fields. The input must match the format's byte size.
export result::Result<collections::List<int>> unpack(text format, bytes::Span input) {
    auto fields=layout(format)?;
    if(fields.size!=input.size()) {
        return result::err_with<collections::List<int>>(-1, "binary size does not match format");
    }
    using auto values=collections::List<int>();
    int offset=0;
    FormatRun run;
    for(auto index,auto code in format) {
        if(index==0) { continue; }
        bool ready=run.read(code)?;
        if(!ready) { continue; }
        if(code=='x') {
            offset+=run.repeat;
            continue;
        }
        int cells=width(code);
        bool signed_value=signed_field(code);
        for(int field=0;field<run.repeat;field++) {
            int value=0;
            for(int byte=0;byte<cells;byte++) {
                int slot=(fields.little)?cells-1-byte:byte;
                int part=input.get(offset+slot)?;
                if(byte==0 && part>=128 && signed_value) { part-=256; }
                value=value*256+part;
            }
            values.append(value)?;
            offset+=cells;
        }
    }
    return move(values);
}
