#ifndef __JSON_WRITER_Y__
#define __JSON_WRITER_Y__

#include <text_builder.y>
#include <decimal.y>

#define JSON_WRITER_OBJECT_EMPTY 1
#define JSON_WRITER_OBJECT_KEY 2
#define JSON_WRITER_OBJECT_AFTER 3
#define JSON_WRITER_ARRAY_EMPTY 4
#define JSON_WRITER_ARRAY_AFTER 5

int json_quoted_size(int points[1024], int count){
    if(count<0){return -1;}
    if(count>1023){return -2;}
    int length;length=2;
    int i;int point;
    for(i=0;i<count;i++){
        point=points[i];
        if(point<0 || point>1114111 || (point>=55296 && point<=57343)){return -1;}
        if(point<32){length+=6;}
        else{
            if(point==34 || point==92){length+=2;}
            else{length++;}
        }
    }
    return length;
}

class JsonWriter{
    StringBuilder text;
    int frames[64];
    int depth;
    int have_root;

    void init(){
        text.init();
        depth=0;
        have_root=0;
    }

    int begin_value(int count, int extra_close){
        int comma;comma=0;
        int mode;
        if(depth==0){
            if(have_root!=0){return -1;}
        }else{
            mode=frames[depth-1];
            if(mode==JSON_WRITER_ARRAY_AFTER){comma=1;}
            else{
                if(mode!=JSON_WRITER_ARRAY_EMPTY && mode!=JSON_WRITER_OBJECT_KEY){return -1;}
            }
        }
        // Retain space to close all currently open containers.
        if(count+comma+depth+extra_close>1023-text.length()){return -2;}
        if(comma==1){text.append_char(44);}
        if(depth==0){have_root=1;}
        else{
            if(mode==JSON_WRITER_OBJECT_KEY){frames[depth-1]=JSON_WRITER_OBJECT_AFTER;}
            else{frames[depth-1]=JSON_WRITER_ARRAY_AFTER;}
        }
        return 0;
    }

    int open_container(int point, int mode){
        if(depth>=64){return -2;}
        int status;status=this.begin_value(1,1);
        if(status!=0){return status;}
        text.append_char(point);
        frames[depth]=mode;
        depth++;
        return 0;
    }

    int begin_object(){
        return this.open_container(123,JSON_WRITER_OBJECT_EMPTY);
    }

    int begin_array(){
        return this.open_container(91,JSON_WRITER_ARRAY_EMPTY);
    }

    int close_container(int point, int empty_mode, int after_mode){
        if(depth<1){return -1;}
        int mode;mode=frames[depth-1];
        if(mode!=empty_mode && mode!=after_mode){return -1;}
        text.append_char(point);
        depth--;
        return 0;
    }

    int end_object(){
        return this.close_container(125,JSON_WRITER_OBJECT_EMPTY,JSON_WRITER_OBJECT_AFTER);
    }

    int end_array(){
        return this.close_container(93,JSON_WRITER_ARRAY_EMPTY,JSON_WRITER_ARRAY_AFTER);
    }

    void append_quoted(int points[1024], int count){
        int hex[17]="0123456789abcdef";
        int i;int point;
        text.append_char(34);
        for(i=0;i<count;i++){
            point=points[i];
            if(point<32){
                text.append_char(92);
                text.append_char(117);
                text.append_char(48);
                text.append_char(48);
                text.append_char(hex[point/16]);
                text.append_char(hex[point%16]);
            }else{
                if(point==34 || point==92){text.append_char(92);}
                text.append_char(point);
            }
        }
        text.append_char(34);
    }

    int key(int points[1024], int count){
        if(depth<1){return -1;}
        int frame;frame=depth-1;
        int mode;mode=frames[frame];
        if(mode!=JSON_WRITER_OBJECT_EMPTY && mode!=JSON_WRITER_OBJECT_AFTER){return -1;}
        int size;size=json_quoted_size(points,count);
        if(size<0){return size;}
        int comma;comma=0;
        if(mode==JSON_WRITER_OBJECT_AFTER){comma=1;}
        // Reserve both the colon and space for at least one value character.
        if(size+comma+depth+2>1023-text.length()){return -2;}
        if(comma==1){text.append_char(44);}
        this.append_quoted(points,count);
        text.append_char(58);
        frames[frame]=JSON_WRITER_OBJECT_KEY;
        return 0;
    }

    int write_string(int points[1024], int count){
        int size;size=json_quoted_size(points,count);
        if(size<0){return size;}
        int status;status=this.begin_value(size,0);
        if(status!=0){return status;}
        this.append_quoted(points,count);
        return 0;
    }

    int write_literal(int points[21], int count){
        int status;status=this.begin_value(count,0);
        if(status!=0){return status;}
        text.append(points,count);
        return 0;
    }

    int write_i64(int value){
        int literal[21];int size;
        size=int_to_str_checked(value,literal,21);
        return this.write_literal(literal,size);
    }

    int write_fixed(int value, int scale){
        int literal[32];int size;
        size=format_fixed(value,scale,literal,32);
        if(size<0){return size;}
        return this.write_literal(literal,size);
    }

    int write_boolean(int value){
        if(value==1){int literal[8]="true";return this.write_literal(literal,4);}
        if(value==0){int literal[8]="false";return this.write_literal(literal,5);}
        return -1;
    }

    int write_null(){
        int literal[8]="null";
        return this.write_literal(literal,4);
    }

    int copy_to(int output[1024], int capacity){
        if(have_root!=1 || depth!=0){return -1;}
        return text.copy_to(output,capacity);
    }
};

#endif
