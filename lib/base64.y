#ifndef __BASE64_Y__
#define __BASE64_Y__

#include <memory.y>

#define BASE64_INVALID -1
#define BASE64_SHORT -2

int base64_index(int point){
    if(point>=65 && point<=90){return point-65;}
    if(point>=97 && point<=122){return point-71;}
    if(point>=48 && point<=57){return point+4;}
    if(point==43){return 62;}
    if(point==47){return 63;}
    return -1;
}

// Output is zero-terminated. Exact in-place encoding is supported.
int base64_encode(const int data[], int count, int text[], int capacity){
    if(count<0 || count>len(data) || capacity<0 || capacity>len(text)){return BASE64_INVALID;}
    int size;size=((count+2)/3)*4;
    if(capacity<=size){return BASE64_SHORT;}
    if(array_partially_overlaps(data[:count],text[:size+1])!=0){return BASE64_INVALID;}
    int i;
    for(i=0;i<count;i++){if(data[i]<0 || data[i]>255){return BASE64_INVALID;}}
    int alphabet[65]="ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    int first;int middle;int last;int at;
    text[size]=0;
    for(i=((count+2)/3)*3-3;i>=0;i-=3){
        first=data[i];middle=0;last=0;
        if(i+1<count){middle=data[i+1];}
        if(i+2<count){last=data[i+2];}
        at=(i/3)*4;
        text[at]=alphabet[first/4];
        text[at+1]=alphabet[(first%4)*16+middle/16];
        if(i+1<count){text[at+2]=alphabet[(middle%16)*4+last/64];}
        else{text[at+2]=61;}
        if(i+2<count){text[at+3]=alphabet[last%64];}
        else{text[at+3]=61;}
    }
    return size;
}

// Strict padded standard alphabet. Input and output may have the same base.
int base64_decode(const int text[], int count, int data[], int capacity){
    if(count<0 || count>len(text) || capacity<0 || capacity>len(data) || count%4!=0){return BASE64_INVALID;}
    if(count==0){return 0;}
    int pad;pad=0;
    if(text[count-1]==61){
        pad=1;
        if(text[count-2]==61){pad=2;}
    }
    int i;
    for(i=0;i<count-pad;i++){if(base64_index(text[i])<0){return BASE64_INVALID;}}
    if(pad==1 && base64_index(text[count-2])%4!=0){return BASE64_INVALID;}
    if(pad==2 && base64_index(text[count-3])%16!=0){return BASE64_INVALID;}
    int size;size=(count/4)*3-pad;
    if(capacity<size){return BASE64_SHORT;}
    if(array_partially_overlaps(text[:count],data[:size])!=0){return BASE64_INVALID;}

    int left;int middle;int right;int last;int at;
    for(i=0;i<count;i+=4){
        left=base64_index(text[i]);middle=base64_index(text[i+1]);
        right=base64_index(text[i+2]);last=base64_index(text[i+3]);
        at=(i/4)*3;
        data[at]=left*4+middle/16;
        if(right>=0){data[at+1]=(middle%16)*16+right/4;}
        if(last>=0){data[at+2]=(right%4)*64+last;}
    }
    return size;
}

#endif
