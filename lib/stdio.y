// ═══════════════════════════════════════════
//  Y Compiler Standard Library — stdio.y
//  输入输出函数库
// ═══════════════════════════════════════════

#ifndef __STDIO_Y__
#define __STDIO_Y__

// ── print_int: 输出一个整数（十进制）──
// 支持正数、负数和零
void print_int(int n){
    outnum(n);
}

// ── println_int: 输出一个整数并换行 ──
void println_int(int n){
    print_int(n);
    out(10);
}

// ── print_char: 输出一个字符 ──
void print_char(int ch){
    out(ch);
}

// ── println: 输出换行 ──
void println(){
    out(10);
}

// ── print_str: 输出字符串数组（以0结尾）──
void write_text_stream(int text[256], int length, int stream){
    asm("HOST write_text_stream\n");
}

void print_str(int s[256], int len){
    write_text_stream(s,len,1);
}

// ── print_bool: 输出布尔值（true/false）──
void print_bool(int b){
    if(b!=0){
        // "true"
        out(116); out(114); out(117); out(101);
    }else{
        // "false"
        out(102); out(97); out(108); out(115); out(101);
    }
}

// 读取一个 Unicode 字符，换行返回 10，输入结束返回 -1。
int read_char(){
    int ch;
    ch=in();
    return ch;
}

#define STREAM_STDIN 0
#define STREAM_STDOUT 1
#define STREAM_STDERR 2

// Return 1 for an interactive terminal, 0 for redirection, -1 for an invalid stream.
int is_terminal(int stream){
    asm("HOST is_terminal\n");
    return EAX;
}

// Return 1 for a complete line, 0 for a drained truncated line, -1 for EOF,
// and -2 for invalid buffer arguments. On -2 no input or output is changed.
// Store the copied code-point count in size on complete or truncated lines.
int try_read_line(int buf[256], int capacity, int size[1]){
    asm("HOST try_read_line\n");
    return EAX;
}

int read_line(int buf[256], int capacity){
    int size[1];
    int status;
    status=try_read_line(buf,capacity,size);
    if(status<0){return 0-1;}
    return size[0];
}

// 跳过空白，读取带可选正负号的十进制整数，消费结束该整数的字符。
// 无数字或输入结束时返回 0。
int read_int(){
    int result;
    result=0;
    int neg;
    neg=0;
    int ch;
    ch=in();
    while(ch==32 || ch==9 || ch==10 || ch==13){
        ch=in();
    }
    if(ch==45){
        neg=1;
        ch=in();
    }else if(ch==43){
        ch=in();
    }
    while(ch>=48 && ch<=57){
        result=result*10-(ch-48);
        ch=in();
    }
    if(neg==1){
        return result;
    }
    return 0-result;
}

// Read one whitespace-delimited signed decimal token. Return 1 on success,
// 0 on malformed input or overflow, and -1 at EOF. Leave dest unchanged on failure.
int try_read_int(int dest[1]){
    asm("HOST try_read_int\n");
    return EAX;
}

void print_error_char(int ch){
    asm("ERR $0\n");
}

void print_error_int(int value){
    asm("ERRNUM $0\n");
}

// Write up to len Unicode code points, stopping at the first zero.
void print_error(int text[256], int len){
    write_text_stream(text,len,2);
}

void flush_stdout(){
    asm("FLUSH\n");
}

#endif
