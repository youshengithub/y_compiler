#ifndef __HEX_Y__
#define __HEX_Y__

#include <memory.y>

#define HEX_BAD -1
#define HEX_SHORT -2

int hex_digit_value(int point){
    if(point>=48 && point<=57){return point-48;}
    if(point>=65 && point<=70){return point-55;}
    if(point>=97 && point<=102){return point-87;}
    return -1;
}

// Lowercase hexadecimal with a trailing zero. Supports exact in-place use.
int hex_encode(const int bytes[],int count,int output[],int capacity){
    if(count<0 || count>len(bytes) || capacity<0 || capacity>len(output)){return HEX_BAD;}
    int needed;needed=count*2;
    if(capacity<=needed){return HEX_SHORT;}
    if(array_partially_overlaps(bytes[:count],output[:needed+1])!=0){return HEX_BAD;}
    int i;
    for(i=0;i<count;i++){if(bytes[i]<0 || bytes[i]>255){return HEX_BAD;}}
    int alphabet[17]="0123456789abcdef";
    int byte;
    for(i=count-1;i>=0;i--){
        byte=bytes[i];
        output[i*2]=alphabet[byte/16];
        output[i*2+1]=alphabet[byte%16];
    }
    output[needed]=0;
    return needed;
}

// Accept upper and lower case. Reject odd lengths or a non-hex character.
int hex_decode(const int text[],int count,int output[],int capacity){
    if(count<0 || count>len(text) || capacity<0 || capacity>len(output) || count%2!=0){return HEX_BAD;}
    int required;required=count/2;
    if(capacity<required){return HEX_SHORT;}
    if(array_partially_overlaps(text[:count],output[:required])!=0){return HEX_BAD;}
    int i;
    for(i=0;i<count;i++){if(hex_digit_value(text[i])<0){return HEX_BAD;}}
    int hi;int lo;
    for(i=0;i<count;i+=2){
        hi=hex_digit_value(text[i]);
        lo=hex_digit_value(text[i+1]);
        output[i/2]=hi*16+lo;
    }
    return required;
}

#endif
