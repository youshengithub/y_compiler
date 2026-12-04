#ifndef __BYTE_CURSOR_Y__
#define __BYTE_CURSOR_Y__

#include <binary.y>

#define BYTE_CURSOR_END 0
#define BYTE_CURSOR_OK 1
#define BYTE_CURSOR_BAD -1
#define BYTE_CURSOR_SHORT -2

class ByteCursor{
    int base;
    int length;
    int at;
    int ready;

    int init(int input[1024],int count){
        int address;address=&input[0];
        if(count<0 || count>100000 || address<0 || address>100000-count){return BYTE_CURSOR_BAD;}
        base=address;
        length=count;
        at=0;
        ready=1;
        return 0;
    }

    int remaining(){
        return length-at;
    }

    int position(){
        return at;
    }

    // Copy and consume exactly count bytes. Output must not overlap the borrowed span.
    int copy(int output[1024],int count,int capacity){
        if(ready==0 || count<0 || capacity<0 || capacity>100000){return BYTE_CURSOR_BAD;}
        if(count>length-at || count>capacity){return BYTE_CURSOR_SHORT;}
        int destination;destination=&output[0];
        if(destination<0 || destination>100000-capacity ||
           (count>0 && destination<base+length && base<destination+count)){return BYTE_CURSOR_BAD;}
        int i;int address;int byte;
        for(i=0;i<count;i++){
            address=base+at+i;
            byte=*address;
            if(byte<0 || byte>255){return BYTE_CURSOR_BAD;}
        }
        for(i=0;i<count;i++){
            address=base+at+i;
            output[i]=*address;
        }
        at+=count;
        return count;
    }

    int seek(int offset){
        if(ready==0 || offset<0 || offset>length){return BYTE_CURSOR_BAD;}
        at=offset;
        return 0;
    }

    // Borrow the input span until the cursor is no longer needed.
    int take(int width,int order,int value[1]){
        if(ready==0 || width<1 || width>8 || (order!=BYTE_ORDER_BIG && order!=BYTE_ORDER_LITTLE)){return BYTE_CURSOR_BAD;}
        if(width>length-at){return BYTE_CURSOR_END;}
        int destination;destination=&value[0];
        if(destination<0 || destination>=100000 ||
           (destination>=base && destination<base+length)){return BYTE_CURSOR_BAD;}
        int index;int address;int byte;int total;
        total=0;
        for(index=0;index<width;index++){
            address=base+at+index;
            if(order==BYTE_ORDER_LITTLE){address=base+at+width-1-index;}
            byte=*address;
            if(byte<0 || byte>255){return BYTE_CURSOR_BAD;}
            if(index==0 && width==8 && byte>=128){byte-=256;}
            total=total*256+byte;
        }
        value[0]=total;
        at+=width;
        return BYTE_CURSOR_OK;
    }

    // Read one unsigned base-128 integer, with a signed int64 limit.
    int take_varint(int value[1]){
        if(ready==0){return BYTE_CURSOR_BAD;}
        int destination;destination=&value[0];
        if(destination<0 || destination>=100000 ||
           (destination>=base && destination<base+length)){return BYTE_CURSOR_BAD;}
        int index;int address;int byte;int digit;int total;int factor;
        total=0;factor=1;
        for(index=0;index<9;index++){
            if(index>=length-at){return BYTE_CURSOR_END;}
            address=base+at+index;
            byte=*address;
            if(byte<0 || byte>255){return BYTE_CURSOR_BAD;}
            digit=byte&127;
            total+=digit*factor;
            if(byte<128){
                if(index>0 && digit==0){return BYTE_CURSOR_BAD;}
                value[0]=total;
                at+=index+1;
                return BYTE_CURSOR_OK;
            }
            if(index==8){return BYTE_CURSOR_BAD;}
            factor*=128;
        }
        return BYTE_CURSOR_BAD;
    }

    // Decode the next byte span without advancing after a failed copy.
    int read_utf8(int count,int output[1024],int capacity){
        if(ready==0 || count<0 || capacity<0){return BYTE_CURSOR_BAD;}
        if(count>length-at){return BYTE_CURSOR_SHORT;}
        int first;first=base+at;
        int destination;destination=&output[0];
        if(capacity>100000 || destination<0 || destination>100000-capacity){return BYTE_CURSOR_BAD;}
        if(count>0 && capacity>0 && destination<base+length && base<destination+capacity){
            return BYTE_CURSOR_BAD;
        }
        int status;status=utf8_decode(first,count,output,capacity);
        if(status>=0){at+=count;}
        return status;
    }
};

#endif
