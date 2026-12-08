import std.result as result;
import std.bytes as bytes;
import std.option as options;

int decimal_handle(int value) {
    asm("TDECIMAL $0\n");
    return EAX;
}

int concat_handle(text left, text right) {
    asm("TJOIN $0 $1\n");
    return EAX;
}

int repeat_handle(text source,int count) {
    asm("TREPEAT $0 $1\n");
    return EAX;
}

int format_handle(text pattern) {
    asm("TFORMAT $0 0 0\n");
    return EAX;
}

int decode_handle(bytes::Span source) {
    asm("HOST text_from_bytes\n");
    return EAX;
}

int find_index(text source, text needle) {
    asm("TFIND $0 $1\n");
    return EAX;
}

int find_last_index(text source,text needle) {
    asm("TFIND $0 $1 1\n");
    return EAX;
}

int slice_handle(text source, int start, int count) {
    asm("TSLICE $0 $1 $2\n");
    return EAX;
}

int strip_handle(text source,int edges) {
    asm("TSTRIP $0 $1\n");
    return EAX;
}

int strip_handle(text source,int edges,text characters) {
    asm("TSTRIP $0 $1 $2\n");
    return EAX;
}

int claim(int owner) {
    asm("TCLAIM $0\n");
    return EAX;
}

text borrow_value(int owner) {
    text value;
    asm("TVIEW $0\nMOV $1 EAX\n");
    return value;
}

void release(int owner) {
    asm("TCLOSE $0\n");
}

export class OwnedText {
    private int owner;

    void init(int handle) {
        owner=handle;
    }

    borrow text view() const {
        return borrow_value(owner);
    }

    void close() {
        if(owner>0) {
            release(owner);
            owner=0;
        }
    }
};

export class OptionalText {
    private int owner;

    void init(int handle) {
        owner=handle;
    }

    bool is_some() const {
        return owner>0;
    }

    borrow result::Result<text> value() const {
        if(owner<=0) { return result::err_with<text>(-1, "optional text has no value"); }
        return result::ok<text>(borrow_value(owner));
    }

    borrow(this, fallback) text value_or(text fallback) const {
        if(owner>0) { return borrow_value(owner); }
        return fallback;
    }

    borrow text value_or_else<F>(F fallback) const {
        if(owner>0) { return borrow_value(owner); }
        return fallback();
    }

    void close() {
        if(owner>0) {
            release(owner);
            owner=0;
        }
    }
};

/// Accumulates UTF-8 text and returns independent snapshots on demand.
export class Builder {
    private bytes::Buffer data;
    private bool active;

    result::Status append(text value) {
        if(!active) {
            data=bytes::with_capacity(0)?;
            active=true;
        }
        return data.append_text(value);
    }

    int byte_size() const { return data.size(); }

    result::Result<OwnedText> build() const {
        if(!active) { return concat("",""); }
        return from_utf8(data.view());
    }

    void close() {
        data.close();
        active=false;
    }

    void clear() { this.close(); }
};

result::Status claim_new(int owner) {
    if(owner<0) { return result::failure_with(owner, "could not acquire UTF-8 text"); }
    if(claim(owner)==0) { return result::failure_with(-1, "text owner is invalid or already adopted"); }
    return result::success();
}

export result::Result<OwnedText> adopt(int owner) {
    claim_new(owner)?;
    return result::ok<OwnedText>(OwnedText(owner));
}

export result::Result<OptionalText> adopt_optional(int owner) {
    if(owner!=0) { claim_new(owner)?; }
    return result::ok<OptionalText>(OptionalText(owner));
}

export result::Result<OwnedText> decimal(int value) {
    auto owner=decimal_handle(value);
    if(owner<0) { return result::err_with<OwnedText>(owner, "could not format the number"); }
    return adopt(owner);
}

export result::Result<OwnedText> concat(text left, text right) {
    auto owner=concat_handle(left, right);
    if(owner<0) { return result::err_with<OwnedText>(owner, "could not concatenate the text"); }
    return adopt(owner);
}

/// Make an independent copy of borrowed text.
export result::Result<OwnedText> copy(text source) {
    return adopt(concat_handle(source,""));
}

/// Copy a text array or slice, inserting separator between adjacent elements.
export result::Result<OwnedText> join(text separator,const text parts[]) {
    int count=len(parts);
    if(count==0) { return copy(""); }
    if(count==1) { return copy(parts[0]); }
    using auto output=Builder();
    for(int index=0;index<count;index++) {
        if(index>0) { output.append(separator)?; }
        output.append(parts[index])?;
    }
    return output.build();
}

/// Copy the text count times. Nonpositive counts produce empty text.
export result::Result<OwnedText> repeat(text source,int count) {
    auto owner=repeat_handle(source,count);
    if(owner<0) { return result::err_with<OwnedText>(owner, "could not allocate repeated text"); }
    return adopt(owner);
}

export options::Option<int> find(text source, text needle) {
    auto index=find_index(source, needle);
    if(index<0) { return options::none<int>(); }
    return options::some<int>(index);
}

/// Find the last occurrence using Unicode code point indices.
export options::Option<int> rfind(text source,text needle) {
    auto index=find_last_index(source,needle);
    if(index<0) { return options::none<int>(); }
    return options::some<int>(index);
}

export bool contains(text source, text needle) {
    return find_index(source, needle)>=0;
}

export int byte_size(text value) {
    asm("TBYTELEN $0\n");
    return EAX;
}

export int count(text source, text needle) {
    asm("TCOUNT $0 $1\n");
    return EAX;
}

export bool starts_with(text source, text prefix) {
    asm("TSTARTS $0 $1\n");
    return EAX!=0;
}

export bool ends_with(text source, text suffix) {
    asm("TENDS $0 $1\n");
    return EAX!=0;
}

export int compare(text left, text right) {
    asm("TCMP $0 $1\n");
    return EAX;
}

export result::Result<OwnedText> slice(text source, int start, int count) {
    auto owner=slice_handle(source, start, count);
    if(owner==-2) { return result::err_with<OwnedText>(owner, "text slice is out of bounds"); }
    return adopt(owner);
}

/// Three independently owned text pieces, exposed as views of this partition.
export class Partition {
    private OwnedText prefix;
    private OwnedText match;
    private OwnedText suffix;
    private bool ready;

    borrow text before() const {
        if(ready) { return prefix.view(); }
        return "";
    }
    borrow text separator() const {
        if(ready) { return match.view(); }
        return "";
    }
    borrow text after() const {
        if(ready) { return suffix.view(); }
        return "";
    }

    private result::Status assign_parts(text source,text delimiter,int index,bool reverse) {
        if(index<0) {
            prefix=copy((reverse)?u8"":source)?;
            match=copy("")?;
            suffix=copy((reverse)?source:u8"")?;
        } else {
            let tail=index+len(delimiter);
            prefix=slice(source,0,index)?;
            match=copy(delimiter)?;
            suffix=slice(source,tail,len(source)-tail)?;
        }
        ready=true;
        return result::success();
    }

    result::Status capture(text source,text delimiter,bool reverse=false) {
        if(ready) { return result::failure_with(-1,"text partition already holds its pieces"); }
        if(byte_len(delimiter)==0) {
            return result::failure_with(-2,"text separator must contain at least one character");
        }
        let index=(reverse)?find_last_index(source,delimiter):find_index(source,delimiter);
        auto captured=this.assign_parts(source,delimiter,index,reverse);
        if(!captured.is_ok()) { this.close(); }
        return captured;
    }

    void close() {
        prefix.close();
        match.close();
        suffix.close();
        ready=false;
    }
};

result::Result<Partition> partition_at(text source,text delimiter,bool reverse) {
    using auto parts=Partition();
    parts.capture(source,delimiter,reverse)?;
    return move(parts);
}

/// Split once at the first occurrence. A missing separator leaves all text before it.
export result::Result<Partition> partition(text source,text separator) {
    return partition_at(source,separator,false);
}

/// Split once at the last occurrence. A missing separator leaves all text after it.
export result::Result<Partition> rpartition(text source,text separator) {
    return partition_at(source,separator,true);
}

export result::Result<OwnedText> trim(text source) {
    return adopt(strip_handle(source,3));
}

/// Remove Unicode White_Space from both ends.
export result::Result<OwnedText> strip(text source) { return trim(source); }

/// Remove any leading and trailing code point found in characters.
export result::Result<OwnedText> strip(text source,text characters) {
    return adopt(strip_handle(source,3,characters));
}

export result::Result<OwnedText> lstrip(text source) { return adopt(strip_handle(source,1)); }
export result::Result<OwnedText> lstrip(text source,text characters) {
    return adopt(strip_handle(source,1,characters));
}

export result::Result<OwnedText> rstrip(text source) { return adopt(strip_handle(source,2)); }
export result::Result<OwnedText> rstrip(text source,text characters) {
    return adopt(strip_handle(source,2,characters));
}

/// Remove one complete prefix when it matches, returning independent text.
export result::Result<OwnedText> removeprefix(text source,text prefix) {
    if(!starts_with(source,prefix)) { return copy(source); }
    let start=len(prefix);
    return slice(source,start,len(source)-start);
}

/// Remove one complete suffix when it matches, returning independent text.
export result::Result<OwnedText> removesuffix(text source,text suffix) {
    if(!ends_with(source,suffix)) { return copy(source); }
    return slice(source,0,len(source)-len(suffix));
}

int replace_handle(text source, text old, text replacement, int count) {
    asm("TREPLACE $0 $1 $2 $3\n");
    return EAX;
}

export result::Result<OwnedText> replace(text source, text old, text replacement, int count=-1) {
    auto owner=replace_handle(source,old,replacement,count);
    if(owner<0) { return result::err_with<OwnedText>(owner, "could not allocate replacement text"); }
    return adopt(owner);
}

int split_piece(text source, text separator, int position, bool remainder, ref int following) {
    asm("TSPLIT $0 $1 $2 $3\nMOV @4 EBX\n");
    return EAX;
}

int split_space_piece(text source,int position,bool remainder,ref int following) {
    asm("TSPLITWS $0 $1 $2\nMOV @3 EBX\n");
    return EAX;
}

int split_line_piece(text source,int position,bool keepends,ref int following) {
    asm("TSPLITLN $0 $1 $2\nMOV @3 EBX\n");
    return EAX;
}

export class Splitter {
    private text source;
    private text separator;
    private int position;
    private bool ready;
    private bool closed;
    private bool whitespace;
    private bool line_mode;
    private bool keep_ends;
    private int remaining;
    private OwnedText current;

    void init(text input,text delimiter,bool split_space=false,int maxsplit=-1,
              bool split_lines=false,bool keepends=false) {
        source=input;
        separator=delimiter;
        whitespace=split_space;
        line_mode=split_lines;
        keep_ends=keepends;
        remaining=maxsplit;
        position=0;
        ready=false;
        closed=false;
    }

    result::Result<bool> next() {
        if(closed) { return result::err_with<bool>(-1, "text splitter is closed"); }
        current.close();
        ready=false;
        if(position<0) { return result::ok<bool>(false); }

        int following;
        int owner;
        if(line_mode) {
            owner=split_line_piece(source,position,keep_ends,&following);
        } else if(whitespace) {
            owner=split_space_piece(source,position,remaining==0,&following);
        } else {
            owner=split_piece(source,separator,position,remaining==0,&following);
        }
        if(owner==-2) { return result::err_with<bool>(owner, "invalid text separator or split position"); }
        if(owner<0) { return result::err_with<bool>(owner, "could not copy the split text field"); }
        if(owner==0) {
            position=following;
            return result::ok(false);
        }
        current=adopt(owner)?;
        if(remaining>0) { remaining--; }
        position=following;
        ready=true;
        return result::ok(true);
    }

    borrow result::Result<text> value() const {
        if(!ready) { return result::err_with<text>(-1, "text splitter has no current field"); }
        return result::ok(current.view());
    }

    void close() {
        current.close();
        ready=false;
        closed=true;
    }
};

export borrow(source, separator) result::Result<Splitter> split(text source, text separator, int maxsplit=-1) {
    if(byte_len(separator)==0) {
        return result::err_with<Splitter>(-2, "text separator must contain at least one character");
    }
    return result::ok<Splitter>(Splitter(source,separator,maxsplit=maxsplit));
}

/// Stream words separated by Unicode whitespace, skipping empty fields.
export borrow(source) result::Result<Splitter> words(text source,int maxsplit=-1) {
    return result::ok(Splitter(source,"",true,maxsplit));
}

/// Stream Unicode lines, optionally retaining their original line endings.
export borrow(source) result::Result<Splitter> lines(text source,bool keepends=false) {
    return result::ok<Splitter>(Splitter(source,"",split_lines=true,keepends=keepends));
}

bool number_space(int point) {
    // Unicode White_Space, shared with the text trimming contract.
    return (point>=0x09 && point<=0x0d) || point==0x20 || point==0x85 || point==0xa0 ||
           point==0x1680 || (point>=0x2000 && point<=0x200a) || point==0x2028 || point==0x2029 ||
           point==0x202f || point==0x205f || point==0x3000;
}

int integer_digit(int point) {
    if(point>='0' && point<='9') { return point-'0'; }
    if(point>='a' && point<='z') { return point-'a'+10; }
    if(point>='A' && point<='Z') { return point-'A'+10; }
    return -1;
}

int prefixed_base(int point) {
    if(point=='b' || point=='B') { return 2; }
    if(point=='o' || point=='O') { return 8; }
    if(point=='x' || point=='X') { return 16; }
    return 0;
}

result::Result<int> invalid_integer() {
    return result::err_with<int>(-1, "text is not a valid integer");
}

export result::Result<int> parse_int(text source, int base=10) {
    if(base!=0 && (base<2 || base>36)) {
        return result::err_with<int>(-3, "integer base must be zero or between 2 and 36");
    }
    int radix=(base==0)?10:base;
    int limit=-9223372036854775807;
    int value=0;
    bool leading=true;
    bool first_digit=true;
    bool prefix=false;
    bool after_digit=false;
    bool trailing=false;
    bool overflow=false;
    bool negative=false;

    for(auto point in source) {
        if(number_space(point)) {
            if(leading) { continue; }
            if(!after_digit) { return invalid_integer(); }
            trailing=true;
            continue;
        }
        if(trailing) { return invalid_integer(); }
        if(leading) {
            leading=false;
            if(point=='-') {
                negative=true;
                limit=-9223372036854775808;
                continue;
            }
            if(point=='+') { continue; }
        }
        if(prefix) {
            prefix=false;
            auto identified=prefixed_base(point);
            if(identified!=0 && (base==0 || base==identified)) {
                radix=identified;
                after_digit=false;
                continue;
            }
        }
        if(point=='_') {
            if(!after_digit) { return invalid_integer(); }
            after_digit=false;
            continue;
        }

        auto digit=integer_digit(point);
        if(digit<0 || digit>=radix) { return invalid_integer(); }
        // Accumulate negatively so the minimum signed value is representable.
        if(!overflow) {
            // Integer division floors, so add radix - 1 to round the lower bound up.
            if(value<(limit+digit+radix-1)/radix) { overflow=true; }
            else { value=value*radix-digit; }
        }
        prefix=first_digit && digit==0;
        first_digit=false;
        after_digit=true;
    }
    if(!after_digit) { return invalid_integer(); }
    if(overflow) { return result::err_with<int>(-2, "integer is outside the signed 64-bit range"); }
    return result::ok((negative)?value:0-value);
}

int parse_real_value(text source, ref real value) {
    asm("HOST parse_real_text\n");
    return EAX;
}

export result::Result<real> parse_real(text source) {
    real value;
    if(!parse_real_value(source,&value)) {
        return result::err_with<real>(-1, "text is not a finite decimal number");
    }
    return result::ok<real>(value);
}

result::Result<OwnedText> formatted(int owner) {
    if(owner==-2) { return result::err_with<OwnedText>(owner, "text format requires {}, {{ or }} at each brace"); }
    if(owner==-3) { return result::err_with<OwnedText>(owner, "text format argument count does not match its placeholders"); }
    if(owner==-4) { return result::err_with<OwnedText>(owner, "could not render a text format argument"); }
    return adopt(owner);
}

export result::Result<OwnedText> format(text pattern) {
    return formatted(format_handle(pattern));
}

export result::Result<OwnedText> from_utf8(bytes::Span source) {
    auto owner=decode_handle(source);
    if(owner<0) { return result::err_with<OwnedText>(owner, "could not decode the byte span as UTF-8"); }
    return adopt(owner);
}
