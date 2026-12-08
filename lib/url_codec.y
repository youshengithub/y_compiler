#ifndef __URL_CODEC_Y__
#define __URL_CODEC_Y__

#include <utf8.y>
#include <hex.y>

#define URL_CODEC_INVALID -1
#define URL_CODEC_SHORT -2

int url_unreserved(int value){
    if((value>=65 && value<=90) || (value>=97 && value<=122) ||
       (value>=48 && value<=57) || value==45 || value==46 || value==95 || value==126){
        return 1;
    }
    return 0;
}

int url_hex_digit(int point){
    return hex_digit_value(point);
}

class UrlComponentCodec{
    int bytes[4096];
    int points[4096];

    // Encode an individual component as UTF-8 bytes with reserved bytes escaped.
    int encode(const int input[], int count, int output[], int capacity){
        if(count<0 || count>1024 || count>len(input) || capacity<0 || capacity>len(output)){
            return URL_CODEC_INVALID;
        }
        int source[1024];
        if(count>0 && array_move_view(source,input[:count])!=count){return URL_CODEC_INVALID;}
        int size;size=utf8_encode(source,count,bytes,4096);
        if(size<0){return URL_CODEC_INVALID;}
        int required;required=0;
        int i;
        for(i=0;i<size;i++){
            if(url_unreserved(bytes[i])==1){required++;}
            else{required+=3;}
        }
        if(capacity<=required){return URL_CODEC_SHORT;}
        int hex[17]="0123456789ABCDEF";
        int at;int byte;at=0;
        for(i=0;i<size;i++){
            byte=bytes[i];
            if(url_unreserved(byte)==1){output[at]=byte;at++;}
            else{
                output[at]=37;at++;
                output[at]=hex[byte/16];at++;
                output[at]=hex[byte%16];at++;
            }
        }
        output[required]=0;
        return required;
    }

    // Decode percent-escaped bytes and keep bare ASCII, including a plus sign.
    int decode(const int input[], int count, int output[], int capacity){
        if(count<0 || count>12288 || count>len(input) || capacity<0 || capacity>len(output)){
            return URL_CODEC_INVALID;
        }
        int i;int end;int byte;int hi;int lo;
        i=0;end=0;
        while(i<count){
            if(end==4096){return URL_CODEC_INVALID;}
            byte=input[i];i++;
            if(byte==37){
                if(count-i<2){return URL_CODEC_INVALID;}
                hi=url_hex_digit(input[i]);lo=url_hex_digit(input[i+1]);
                if(hi<0 || lo<0){return URL_CODEC_INVALID;}
                byte=hi*16+lo;i+=2;
            }else{
                if(byte<1 || byte>127){return URL_CODEC_INVALID;}
            }
            bytes[end]=byte;end++;
        }
        int size;size=utf8_decode(bytes,end,points,4096);
        if(size<0){return URL_CODEC_INVALID;}
        if(capacity<=size){return URL_CODEC_SHORT;}
        for(i=0;i<size;i++){output[i]=points[i];}
        output[size]=0;
        return size;
    }
};

#endif
