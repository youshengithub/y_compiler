// ═══════════════════════════════════════════
//  Y Compiler Standard Library — string.y
//  字符串操作库
//  注意：字符串使用 int 数组存储，以 0 结尾
// ═══════════════════════════════════════════

#ifndef __STRING_Y__
#define __STRING_Y__

// ── strlen: 返回字符串长度（不含结尾 0）──
int strlen(int s[256], int max_len){
    int i;
    i=0;
    while(i<max_len){
        if(s[i]==0){
            return i;
        }
        i++;
    }
    return i;
}

// ── strcmp: 比较两个字符串 ──
// 返回 0 表示相等，正数表示 a>b，负数表示 a<b
int strcmp(int a[256], int b[256], int max_len){
    int i;
    for(i=0;i<max_len;i++){
        if(a[i]==0){
            if(b[i]==0){ return 0; }
            return 0-1;
        }
        if(b[i]==0){ return 1; }
        if(a[i]<b[i]){ return 0-1; }
        if(a[i]>b[i]){ return 1; }
    }
    return 0;
}

// ── strcpy: 复制字符串 b 到 a ──
void strcpy(int a[256], int b[256], int max_len){
    int i;
    for(i=0;i<max_len;i++){
        a[i]=b[i];
        if(b[i]==0){
            return;
        }
    }
}

// ── strcat: 将字符串 b 追加到 a 后面 ──
void strcat(int a[256], int b[256], int a_max, int b_max){
    if(a_max<=0){return;}
    int a_len;
    a_len=strlen(a,a_max);
    if(a_len>=a_max){
        a[a_max-1]=0;
        return;
    }
    int available;
    available=a_max-a_len-1;
    int i;
    i=0;
    while(i<b_max && i<available){
        if(b[i]==0){
            a[a_len+i]=0;
            return;
        }
        a[a_len+i]=b[i];
        i++;
    }
    a[a_len+i]=0;
}

// ── char_at: 返回字符串第 idx 个字符 ──
int char_at(int s[256], int idx){
    return s[idx];
}

// ── to_upper: 小写转大写 ──
int to_upper(int ch){
    if(ch>=97){
        if(ch<=122){
            return ch-32;
        }
    }
    return ch;
}

// ── to_lower: 大写转小写 ──
int to_lower(int ch){
    if(ch>=65){
        if(ch<=90){
            return ch+32;
        }
    }
    return ch;
}

// ── is_alpha: 判断是否为字母 ──
int is_alpha(int ch){
    if(ch>=65){
        if(ch<=90){ return 1; }
    }
    if(ch>=97){
        if(ch<=122){ return 1; }
    }
    return 0;
}

// ── is_digit: 判断是否为数字字符 ──
int is_digit(int ch){
    if(ch>=48){
        if(ch<=57){ return 1; }
    }
    return 0;
}

// ── is_space: 判断是否为空白字符 ──
int is_space(int ch){
    if(ch==32){ return 1; }
    if(ch==9){ return 1; }
    if(ch==10){ return 1; }
    if(ch==13){ return 1; }
    return 0;
}

// Return the printed length, or -1 without writing when capacity is too small.
int int_to_str_checked(int n, int buf[21], int capacity){
    int negative;
    negative=0;
    if(n<0){
        negative=1;
    }else{
        n=0-n;
    }

    // Keep the magnitude negative so INT64_MIN remains representable.
    int digits[19];
    int length;
    int remainder;
    length=0;
    while(n<0){
        remainder=n%-10;
        digits[length]=48-remainder;
        n=(n-remainder)/10;
        length++;
    }
    if(length==0){
        digits[0]=48;
        length=1;
    }
    int required;
    required=length+negative;
    if(capacity<=required){return 0-1;}

    int out_pos;
    out_pos=0;
    if(negative==1){
        buf[0]=45;
        out_pos=1;
    }
    int i;
    i=length-1;
    while(i>=0){
        buf[out_pos]=digits[i];
        out_pos++;
        i--;
    }
    buf[out_pos]=0;
    return required;
}

int int_to_str(int n, int buf[21]){
    return int_to_str_checked(n,buf,21);
}

// Parse a complete signed decimal field. Leave the result unchanged on failure.
int parse_int(int text[256], int count, int result[1]){
    if(count<=0){return 0;}
    int i;i=0;
    int negative;negative=0;
    int point;point=text[0];
    if(point==45 || point==43){
        if(point==45){negative=1;}
        i=1;
    }
    if(i>=count){return 0;}
    int value;value=0;
    int limit;limit=7+negative;
    int digit;
    while(i<count){
        point=text[i];
        if(point<48 || point>57){return 0;}
        digit=point-48;
        if(value< -922337203685477580){return 0;}
        if(value== -922337203685477580 && digit>limit){return 0;}
        value=value*10-digit;
        i++;
    }
    if(negative==0){value=0-value;}
    result[0]=value;
    return 1;
}

void string_prefix_table(int pattern[256], int count, int prefix[256]){
    if(count<=0 || count>256){return;}
    int matched;matched=0;
    int i;prefix[0]=0;
    for(i=1;i<count;i++){
        while(matched>0 && pattern[i]!=pattern[matched]){
            matched=prefix[matched-1];
        }
        if(pattern[i]==pattern[matched]){matched++;}
        prefix[i]=matched;
    }
}

int string_find_prepared(int text[256], int count, int pattern[256], int pattern_count, int prefix[256]){
    if(count<0 || pattern_count<0 || pattern_count>256 || pattern_count>count){return -1;}
    if(pattern_count==0){return 0;}
    int matched;matched=0;
    int i;
    for(i=0;i<count;i++){
        while(matched>0 && text[i]!=pattern[matched]){
            matched=prefix[matched-1];
        }
        if(text[i]==pattern[matched]){matched++;}
        if(matched==pattern_count){return i+1-pattern_count;}
    }
    return -1;
}

// Return the first matching code-point index, or -1.
int string_find(int text[256], int count, int pattern[256], int pattern_count){
    if(count<0 || pattern_count<0 || pattern_count>256 || pattern_count>count){return -1;}
    if(pattern_count==0){return 0;}
    int prefix[256];
    string_prefix_table(pattern,pattern_count,prefix);
    return string_find_prepared(text,count,pattern,pattern_count,prefix);
}

#endif
