import std.result as result;
import std.text as strings;

export void println(){
    out(10);
}

export void println(int value){
    outnum(value);
    out(10);
}

export void println(real value){
    outnum(value);
    out(10);
}

export void println(bool value){
    out((value) ? u8"true\n" : u8"false\n");
}

export void println(text value){
    out(value);
    out(10);
}

export void print_text(const int value[]){
    write_text(value, 1);
}

export void println_text(const int value[]){
    print_text(value);
    out(10);
}

int input_line_handle(int maximum){
    asm("HOST stdin_read_line_text\n");
    return EAX;
}

export result::Result<strings::OptionalText> read_line(int maximum=16777216){
    auto owner=input_line_handle(maximum);
    if(owner==-2) { return result::err_with<strings::OptionalText>(owner, "input line exceeds its byte limit"); }
    if(owner==-3) { return result::err_with<strings::OptionalText>(owner, "input line is not valid Unicode"); }
    if(owner==-4) { return result::err_with<strings::OptionalText>(owner, "could not allocate input line"); }
    if(owner<0) { return result::err_with<strings::OptionalText>(owner, "could not read stdin or invalid byte limit"); }
    return strings::adopt_optional(owner);
}

void write_text(const int text[], int stream){
    asm("HOST write_text_stream\n");
}

int print_format_status(text pattern){
    asm("TFOUT $0 0 0\n");
    return EAX;
}

result::Status formatted_output(int code){
    if(code==0) { return result::success(); }
    if(code==-2) { return result::failure_with(code, "text format requires {}, {{ or }} at each brace"); }
    if(code==-3) { return result::failure_with(code, "text format argument count does not match its placeholders"); }
    if(code==-4) { return result::failure_with(code, "could not render a text format argument"); }
    if(code==-5) { return result::failure_with(code, "could not write stdout"); }
    return result::failure_with(code, "could not format output");
}

export result::Status print_format(text pattern){
    return formatted_output(print_format_status(pattern));
}

// Interpolated println uses the formatter but has the same void contract as println(text).
void interpolated_line(int status) {}
