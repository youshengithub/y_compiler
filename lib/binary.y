#ifndef __BINARY_Y__
#define __BINARY_Y__

#include <utf8.y>
#include <memory.y>

#define BYTE_ORDER_BIG 0
#define BYTE_ORDER_LITTLE 1

class BinaryBuffer{
    int storage[1024];
    int used;
    int position;

    void init(){
        used=0;
        position=0;
    }

    int size(){
        return used;
    }

    int remaining(){
        return used-position;
    }

    int seek(int offset){
        if(offset<0 || offset>used){return -1;}
        position=offset;
        return 0;
    }

    // Import a byte span and reset the read cursor.
    int assign(int input[1024], int count){
        if(count<0){return -1;}
        if(count>1024){return -2;}
        int i;
        for(i=0;i<count;i++){
            if(input[i]<0 || input[i]>255){return -1;}
        }
        for(i=0;i<count;i++){storage[i]=input[i];}
        used=count;
        position=0;
        return count;
    }

    // Copy all bytes without advancing the read cursor.
    int copy_to(int output[1024], int capacity){
        if(capacity<0){return -1;}
        if(capacity<used){return -2;}
        return array_move(output,storage,used);
    }

    // Append exactly count validated bytes. A failed write keeps the length.
    int append(int input[1024],int count){
        if(count<0){return -1;}
        if(count>1024-used){return -2;}
        int base;int target;
        base=&input[0];target=&storage[used];
        if(base<0 || base>100000-count){return -1;}
        if(base!=target && count>0 && base<target+count && target<base+count){return -1;}
        int i;
        for(i=0;i<count;i++){
            if(input[i]<0 || input[i]>255){return -1;}
        }
        if(array_move(&storage[used],input,count)!=count){return -1;}
        used+=count;
        return count;
    }

    // Append UTF-8 bytes and return the number written.
    int write_utf8(int points[1024], int count){
        int size;size=utf8_encode(points,count,&storage[used],1024-used);
        if(size>=0){used+=size;}
        return size;
    }

    // Decode exactly the requested number of bytes, advancing only on success.
    int read_utf8(int count, int points[1024], int capacity){
        if(count<0){return UTF8_INVALID;}
        if(count>used-position){return UTF8_SHORT_BUFFER;}
        int size;size=utf8_decode(&storage[position],count,points,capacity);
        if(size>=0){position+=count;}
        return size;
    }

    // Widths 1 to 7 encode unsigned integers. Width 8 encodes signed i64.
    // Return 1 on success, 0 when full, or -1 for an invalid value or format.
    int write_int(int value, int width, int order){
        if(width<1 || width>8 || (order!=BYTE_ORDER_BIG && order!=BYTE_ORDER_LITTLE)){return -1;}
        int i;
        if(width<8){
            int limit;limit=1;
            for(i=0;i<width;i++){limit*=256;}
            if(value<0 || value>=limit){return -1;}
        }
        if(width>1024-used){return 0;}

        int slot;
        for(i=0;i<width;i++){
            slot=used+i;
            if(order==BYTE_ORDER_BIG){slot=used+width-1-i;}
            storage[slot]=value&255;
            value=value/256;
        }
        used+=width;
        return 1;
    }

    // Append a shortest-form base-128 representation of a nonnegative int64.
    int write_varint(int value){
        if(value<0){return -1;}
        int width;int rest;width=1;rest=value/128;
        while(rest>0){width++;rest=rest/128;}
        if(width>1024-used){return 0;}
        int i;
        for(i=1;i<width;i++){
            storage[used]=128+(value%128);used++;
            value=value/128;
        }
        storage[used]=value;used++;
        return 1;
    }

    // A failed read preserves the cursor and the result cell.
    int read_int(int width, int order, int result[1]){
        if(width<1 || width>8 || (order!=BYTE_ORDER_BIG && order!=BYTE_ORDER_LITTLE)){return -1;}
        if(width>used-position){return 0;}

        int i;int slot;int part;
        int value;value=0;
        for(i=0;i<width;i++){
            slot=position+i;
            if(order==BYTE_ORDER_LITTLE){slot=position+width-1-i;}
            part=storage[slot];
            if(i==0 && width==8 && part>=128){part-=256;}
            value=value*256+part;
        }
        result[0]=value;
        position+=width;
        return 1;
    }
};

#endif
