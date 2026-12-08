import std.result as result;
import std.text as strings;

export int count() {
    asm("HOST args_count\n");
    return EAX;
}

int argument_handle(int index) {
    asm("HOST argument_text\n");
    return EAX;
}

export result::Result<strings::OwnedText> get(int index) {
    auto owner=argument_handle(index);
    if(owner==-1) { return result::err_with<strings::OwnedText>(owner, "argument index is out of bounds"); }
    if(owner==-2) { return result::err_with<strings::OwnedText>(owner, "argument is not valid Unicode"); }
    if(owner==-3) { return result::err_with<strings::OwnedText>(owner, "could not copy argument"); }
    return strings::adopt(owner);
}

bool short_option(text value) {
    if(len(value)!=2 || !strings::starts_with(value, u8"-")) { return false; }
    for(auto index,auto point in value) {
        if(index==1) { return (point>='A' && point<='Z') || (point>='a' && point<='z'); }
    }
    return false;
}

export class Reader {
    private int cursor;
    private bool parse_options;
    private bool closed;
    private bool ready;
    private bool option;
    private int attached;
    private strings::OwnedText selected;
    private strings::OwnedText label;

    void init() {
        this.clear_current();
        cursor=0;
        parse_options=true;
        closed=false;
    }

    private void clear_current() {
        selected.close();
        label.close();
        ready=false;
        option=false;
        attached=-1;
    }

    void close() {
        this.clear_current();
        closed=true;
    }

    result::Result<bool> next() {
        if(closed) { return result::err_with<bool>(-1, "argument reader is closed"); }
        this.clear_current();
        while(cursor<count()) {
            auto raw=get(cursor)?;
            auto value=raw.view();
            if(parse_options && value==u8"--") {
                parse_options=false;
                cursor+=1;
                raw.close();
                continue;
            }

            int first=0;
            auto size=len(value);
            auto end=size;
            if(parse_options && size>2 && strings::starts_with(value,u8"--")) {
                end=strings::find(value,u8"=").value_or(size);
                if(end>2) { first=2; }
            }else if(parse_options && short_option(value)) {
                first=1;
            }
            if(first>0) {
                auto name=strings::slice(value, start=first, count=end-first);
                if(!name.is_ok()) {
                    auto problem=name.error();
                    raw.close();
                    return result::err_with<bool>(problem.code,problem.message);
                }
                label=name.value();
                option=true;
                if(end<size) { attached=end+1; }
            }
            selected=raw;
            ready=true;
            cursor+=1;
            return result::ok(true);
        }
        return result::ok(false);
    }

    bool is_option() const {
        return ready && option;
    }

    bool has_attached_value() const {
        return ready && attached>=0;
    }

    borrow result::Result<text> name() const {
        if(!ready) { return result::err_with<text>(-1, "argument reader has no current argument"); }
        if(option) { return result::ok(label.view()); }
        return result::ok(selected.view());
    }

    result::Result<strings::OwnedText> take_value() {
        if(!this.is_option()) {
            return result::err_with<strings::OwnedText>(-1, "a value requires a current option");
        }
        if(attached>=0) {
            auto value=selected.view();
            auto part=strings::slice(value,start=attached,count=len(value)-attached)?;
            this.clear_current();
            return result::ok(part);
        }
        if(cursor>=count()) {
            return result::err_with<strings::OwnedText>(-1, "option requires a value");
        }
        auto value=get(cursor)?;
        if(value.view()==u8"--") {
            value.close();
            return result::err_with<strings::OwnedText>(-1, "option requires a value before --");
        }
        cursor+=1;
        this.clear_current();
        return result::ok(value);
    }
};
