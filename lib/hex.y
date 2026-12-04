#ifndef __HEX_Y__
#define __HEX_Y__

#define HEX_BAD -1
#define HEX_SHORT -2

int hex_digit_value(int point){
    if(point>=48 && point<=57){return point-48;}
    if(point>=65 && point<=70){return point-55;}
    if(point>=97 && point<=102){return point-87;}
    return -1;
}

int hex_span(int address,int length){
    if(address<0 || length<0 || length>100000 || address>100000-length){return 0;}
    return 1;
}

int hex_overlap(int left,int first,int right,int second){
    if(left==right || first==0 || second==0){return 0;}
    if(left<right+second && right<left+first){return 1;}
    return 0;
}

// Lowercase hexadecimal with a trailing zero. Supports exact in-place use.
int hex_encode(int bytes[1024],int count,int output[2049],int capacity){
    int base;int target;
    base=&bytes[0];target=&output[0];
    if(hex_span(base,count)==0 || hex_span(target,capacity)==0){return HEX_BAD;}
    int needed;needed=count*2;
    if(capacity<=needed){return HEX_SHORT;}
    if(hex_overlap(base,count,target,needed+1)!=0){return HEX_BAD;}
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
int hex_decode(int text[2048],int count,int output[1024],int capacity){
    int base;int target;
    base=&text[0];target=&output[0];
    if(hex_span(base,count)==0 || hex_span(target,capacity)==0 || count%2!=0){return HEX_BAD;}
    int required;required=count/2;
    if(capacity<required){return HEX_SHORT;}
    if(hex_overlap(base,count,target,required)!=0){return HEX_BAD;}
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
