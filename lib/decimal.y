#ifndef __DECIMAL_Y__
#define __DECIMAL_Y__

#include <string.y>

// Parse a decimal exactly as value * 10^scale. Return 1 on success or 0
// when it cannot be represented without rounding in a signed 64-bit cell.
int parse_fixed(int text[256], int count, int scale, int result[1]){
    if(count<1 || count>4096 || scale<0 || scale>18){return 0;}
    int first;first=0;
    int end;end=count;
    while(first<end && is_space(text[first])==1){first++;}
    while(first<end && is_space(text[end-1])==1){end--;}
    if(first==end){return 0;}

    int negative;negative=0;
    if(text[first]==45){negative=1;first++;}
    else{if(text[first]==43){first++;}}

    int digits[19];int digit_count;int significant;int zeros;
    int fraction;int seen_dot;
    digit_count=0;significant=0;zeros=0;fraction=0;seen_dot=0;
    int point;
    while(first<end){
        point=text[first];
        if(is_digit(point)==1){
            digit_count++;
            fraction+=seen_dot;
            if(significant>0 || point!=48){
                if(significant<19){digits[significant]=point;}
                significant++;
                if(point==48){zeros++;}else{zeros=0;}
            }
        }else{
            if(point!=46 || seen_dot!=0){break;}
            seen_dot=1;
        }
        first++;
    }
    if(digit_count==0){return 0;}

    int exponent;exponent=0;
    if(first<end && (text[first]==69 || text[first]==101)){
        first++;
        int exponent_sign;exponent_sign=1;
        if(first<end && text[first]==45){exponent_sign=-1;first++;}
        else{if(first<end && text[first]==43){first++;}}
        int start;start=first;
        while(first<end && is_digit(text[first])==1){
            // This bound is greater than the input length plus the allowed scale.
            if(exponent<8192){
                exponent=exponent*10+text[first]-48;
                if(exponent>8192){exponent=8192;}
            }
            first++;
        }
        if(first==start){return 0;}
        exponent*=exponent_sign;
    }
    if(first!=end){return 0;}

    if(significant==0){result[0]=0;return 1;}

    int padding;padding=exponent+scale-fraction;
    if(padding<0){
        if(zeros<0-padding){return 0;}
        significant+=padding;
        padding=0;
    }
    if(significant+padding>19){return 0;}

    int integer[21];int size;size=0;
    if(negative==1){integer[0]=45;size=1;}
    int i;
    for(i=0;i<significant;i++){integer[size]=digits[i];size++;}
    for(i=0;i<padding;i++){integer[size]=48;size++;}
    return parse_int(integer,size,result);
}

// Return the number of code points written, or -2 if capacity is too small.
int format_fixed(int value, int scale, int output[256], int capacity){
    if(scale<0 || scale>18 || capacity<0){return -1;}
    int digits[21];int length;
    length=int_to_str_checked(value,digits,21);
    int sign;sign=0;
    if(value<0){sign=1;}
    int whole;whole=length-scale;
    int size;size=whole;
    if(size<=sign){size=sign+1;}
    if(scale>0){size+=scale+1;}
    if(capacity<=size){return -2;}

    int at;at=0;
    if(sign==1){output[0]=45;at=1;}
    if(whole<=sign){output[at]=48;at++;}
    int i;
    for(i=sign;i<whole;i++){output[at]=digits[i];at++;}
    if(scale>0){
        output[at]=46;at++;
        for(i=whole;i<sign;i++){output[at]=48;at++;}
        if(whole<sign){whole=sign;}
        for(i=whole;i<length;i++){output[at]=digits[i];at++;}
    }
    output[at]=0;
    return at;
}

#endif
