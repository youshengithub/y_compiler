#ifndef __UTF8_FILE_Y__
#define __UTF8_FILE_Y__

#include <buffered_file.y>
#include <utf8.y>

#define UTF8_FILE_EOF -1
#define UTF8_FILE_INVALID -2
#define UTF8_FILE_IO -3

class Utf8FileReader{
    BufferedFileReader bytes;
    int pushed;

    void init(){
        bytes.init();
        pushed=-1;
    }

    int open(int path[4096],int length){
        if(bytes.open(path,length)!=0){return UTF8_FILE_IO;}
        pushed=-1;
        return 0;
    }

    // Return a Unicode scalar, preserving an unexpected new lead byte.
    int read_char(){
        int lead;
        if(pushed<0){lead=bytes.get();}
        else{lead=pushed;pushed=-1;}
        if(lead==BUFFERED_FILE_EOF){return UTF8_FILE_EOF;}
        if(lead<0){return UTF8_FILE_IO;}
        if(lead<128){return lead;}

        int width;int value;int minimum;
        if(lead>=194 && lead<224){width=2;value=lead&31;minimum=128;}
        else{
            if(lead>=224 && lead<240){width=3;value=lead&15;minimum=2048;}
            else{
                if(lead>=240 && lead<=244){width=4;value=lead&7;minimum=65536;}
                else{return UTF8_FILE_INVALID;}
            }
        }
        int i;int part;
        for(i=1;i<width;i++){
            part=bytes.get();
            if(part==BUFFERED_FILE_EOF){return UTF8_FILE_INVALID;}
            if(part<0){return UTF8_FILE_IO;}
            if(part<128 || part>191){pushed=part;return UTF8_FILE_INVALID;}
            value=value*64+(part&63);
        }
        if(value<minimum || utf8_width(value)<0){return UTF8_FILE_INVALID;}
        return value;
    }

    // Read LF or CRLF-terminated text. On truncation, consume the whole line.
    // Invalid UTF-8 drains that line and returns UTF8_FILE_INVALID.
    int read_line(int output[1024],int capacity,int size[1]){
        int base;int result;
        base=&output[0];result=&size[0];
        if(capacity<1 || capacity>100000 || base<0 || base>100000-capacity ||
           result<0 || result>=100000 || (result>=base && result<base+capacity)){return UTF8_FILE_IO;}
        int first;first=this.read_char();
        if(first==UTF8_FILE_EOF){return UTF8_FILE_EOF;}
        int curr;curr=first;
        int next;int copied;int status;int invalid;
        copied=0;status=1;invalid=0;
        while(curr!=10 && curr!=UTF8_FILE_EOF){
            if(curr==UTF8_FILE_IO){return UTF8_FILE_IO;}
            next=this.read_char();
            if(curr==UTF8_FILE_INVALID){invalid=1;}
            else{
                if(curr!=13 || next!=10){
                    if(copied<capacity-1 && invalid==0){output[copied]=curr;copied++;}
                    else{status=0;}
                }
            }
            curr=next;
        }
        output[copied]=0;
        size[0]=copied;
        if(invalid==1){return UTF8_FILE_INVALID;}
        return status;
    }

    int tell(){
        int offset;offset=bytes.tell();
        if(offset<0){return UTF8_FILE_IO;}
        if(pushed>=0){return offset-1;}
        return offset;
    }

    // Offsets count bytes. A failed seek preserves any pending lead byte.
    int seek(int offset,int origin){
        if(origin==SEEK_CURRENT && pushed>=0){
            if(offset==(-9223372036854775808)){return UTF8_FILE_IO;}
            offset--;
        }
        int position;position=bytes.seek(offset,origin);
        if(position<0){return UTF8_FILE_IO;}
        pushed=-1;
        return position;
    }

    int close(){
        int status;status=bytes.close();
        pushed=-1;
        return status;
    }
};

#endif
