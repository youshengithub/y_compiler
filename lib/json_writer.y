#ifndef __JSON_WRITER_Y__
#define __JSON_WRITER_Y__

#include <text_builder.y>
#include <decimal.y>
#include <real.y>
#include <atomic_file.y>
#include <byte_buffer.y>
#include <utf8.y>

#define JSON_WRITER_OBJECT_EMPTY 1
#define JSON_WRITER_OBJECT_KEY 2
#define JSON_WRITER_OBJECT_AFTER 3
#define JSON_WRITER_ARRAY_EMPTY 4
#define JSON_WRITER_ARRAY_AFTER 5
#define JSON_WRITER_FILE 1
#define JSON_WRITER_BUFFER 2

int json_quoted_point_size(int point){
    if(utf8_width(point)<0){return -1;}
    if(point<32){return 6;}
    if(point==34 || point==92){return 2;}
    return 1;
}

int json_quoted_size(const int points[], int count){
    if(count<0 || count>len(points)){return -1;}
    if(count>1023){return -2;}
    int length=2;
    for(int i=0;i<count;i++){
        int size=json_quoted_point_size(points[i]);
        if(size<0){return -1;}
        length+=size;
    }
    return length;
}

class JsonWriter{
    StringBuilder text;
    int frames[64];
    int depth;
    int have_root;
    private AtomicFile output_file;
    private ByteBuffer output_buffer;
    private int target;
    private bool failed;

    void init(){
        if(target!=0){return;}
        text.init();
        depth=0;
        have_root=0;
        failed=false;
    }

    int open_file(int path[],int length){
        if(target!=0 || length<0 || length>len(path) || output_file.begin(path,length)!=0){return -1;}
        this.init();
        target=JSON_WRITER_FILE;
        return 0;
    }

    int open_file(text path){
        int count=len(path);
        if(count==0 || count>1023){return -1;}
        int location[1024];
        for(auto index,auto point in path){
            if(point==0){return -1;}
            location[index]=point;
        }
        return this.open_file(location,count);
    }

    int open_buffer(){
        if(target!=0 || output_buffer.open(0)!=0){return -1;}
        this.init();
        target=JSON_WRITER_BUFFER;
        return 0;
    }

    private int flush_output(){
        if(failed){return -1;}
        int count=text.length();
        if(count==0){return 0;}
        if(target==JSON_WRITER_FILE){
            int expected=utf8_encoded_size(text.cells,count);
            failed=expected<0 || output_file.write_text(text.cells,count)!=expected;
        }else{
            int encoded[4092];
            int size=utf8_encode(text.cells,count,encoded,len(encoded));
            failed=size<0 || output_buffer.append(encoded,size)!=size;
        }
        if(failed){return -1;}
        text.init();
        return 0;
    }

    int seal_buffer(){
        if(target!=JSON_WRITER_BUFFER || have_root!=1 || depth!=0 || this.flush_output()!=0){return -1;}
        return output_buffer.size();
    }

    int buffer_handle(){return output_buffer.handle;}

    int commit(){
        if(target!=JSON_WRITER_FILE || failed || have_root!=1 || depth!=0){return -1;}
        if(this.flush_output()!=0 || output_file.commit()!=0){return -1;}
        target=0;
        this.init();
        return 0;
    }

    int abort(){
        if(target==0){return 0;}
        int status=(target==JSON_WRITER_FILE)?output_file.abort():output_buffer.close();
        if(status!=0){return -1;}
        target=0;
        this.init();
        return 0;
    }

    private void emit_point(int point){
        if(failed){return;}
        if(target!=0 && text.length()==1023 && this.flush_output()!=0){return;}
        text.append_char(point);
    }

    int begin_value(int count, int extra_close){
        if(failed){return -1;}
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
        if(target==0 && count+comma+depth+extra_close>1023-text.length()){return -2;}
        if(comma==1){this.emit_point(44);}
        if(failed){return -1;}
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
        this.emit_point(point);
        if(failed){return -1;}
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
        this.emit_point(point);
        if(failed){return -1;}
        depth--;
        return 0;
    }

    int end_object(){
        return this.close_container(125,JSON_WRITER_OBJECT_EMPTY,JSON_WRITER_OBJECT_AFTER);
    }

    int end_array(){
        return this.close_container(93,JSON_WRITER_ARRAY_EMPTY,JSON_WRITER_ARRAY_AFTER);
    }

    private void emit_quoted_point(int point){
        if(point<32){
            int hex[17]="0123456789abcdef";
            this.emit_point(92);
            this.emit_point(117);
            this.emit_point(48);
            this.emit_point(48);
            this.emit_point(hex[point/16]);
            this.emit_point(hex[point%16]);
        }else{
            if(point==34 || point==92){this.emit_point(92);}
            this.emit_point(point);
        }
    }

    void append_quoted(const int points[], int count){
        if(count<0 || count>len(points)){return;}
        this.emit_point(34);
        for(int i=0;i<count;i++){this.emit_quoted_point(points[i]);}
        this.emit_point(34);
    }

    private int prepare_key(int size){
        if(depth<1){return -1;}
        int frame;frame=depth-1;
        int mode;mode=frames[frame];
        if(mode!=JSON_WRITER_OBJECT_EMPTY && mode!=JSON_WRITER_OBJECT_AFTER){return -1;}
        if(size<0){return size;}
        int comma;comma=0;
        if(mode==JSON_WRITER_OBJECT_AFTER){comma=1;}
        // Reserve both the colon and space for at least one value character.
        if(target==0 && size+comma+depth+2>1023-text.length()){return -2;}
        if(comma==1){this.emit_point(44);}
        if(failed){return -1;}
        return frame;
    }

    private int finish_key(int frame){
        this.emit_point(58);
        if(failed){return -1;}
        frames[frame]=JSON_WRITER_OBJECT_KEY;
        return 0;
    }

    int key(const int points[], int count){
        int frame=this.prepare_key(json_quoted_size(points,count));
        if(frame<0){return frame;}
        this.append_quoted(points,count);
        return this.finish_key(frame);
    }

    private int quoted_text_size(text value){
        int length=2;
        for(auto point in value){length+=json_quoted_point_size(point);}
        return length;
    }

    private void append_quoted_text(text value){
        this.emit_point(34);
        for(auto point in value){this.emit_quoted_point(point);}
        this.emit_point(34);
    }

    int key(text value){
        int size=(target!=0)?0:this.quoted_text_size(value);
        int frame=this.prepare_key(size);
        if(frame<0){return frame;}
        this.append_quoted_text(value);
        return this.finish_key(frame);
    }

    int write_string(const int points[], int count){
        int size;size=json_quoted_size(points,count);
        if(size<0){return size;}
        int status;status=this.begin_value(size,0);
        if(status!=0){return status;}
        this.append_quoted(points,count);
        if(failed){return -1;}
        return 0;
    }

    int write_string(text value){
        int size=(target!=0)?0:this.quoted_text_size(value);
        int status=this.begin_value(size,0);
        if(status!=0){return status;}
        this.append_quoted_text(value);
        if(failed){return -1;}
        return 0;
    }

    int write_literal(int points[], int count){
        if(count<1 || count>len(points) || utf8_encoded_size(points,count)<0){return -1;}
        int status;status=this.begin_value(count,0);
        if(status!=0){return status;}
        if(target!=0){
            int i;
            for(i=0;i<count;i++){this.emit_point(points[i]);}
            if(failed){return -1;}
        }else{text.append(points,count);}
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

    private int write_real_literal(real value,int digits,bool keep_real){
        if(!is_finite_real(value)){return -1;}
        int literal[32];
        int capacity=(keep_real)?len(literal)-2:len(literal);
        int size=format_real(value,digits,literal,capacity);
        if(size<0){return size;}
        for(int i=0;keep_real && i<size;i++){
            if(literal[i]==46 || literal[i]==101 || literal[i]==69){keep_real=false;}
        }
        if(keep_real){
            literal[size]=46;
            literal[size+1]=48;
            size+=2;
        }
        return this.write_literal(literal,size);
    }

    int write_real(real value,int digits=17){
        return this.write_real_literal(value,digits,false);
    }

    int write_real_scalar(real value){
        return this.write_real_literal(value,17,true);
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

    int copy_to(int output[], int capacity){
        if(target!=0 || have_root!=1 || depth!=0){return -1;}
        return text.copy_to(output,capacity);
    }
};

#endif
