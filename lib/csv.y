#ifndef __CSV_Y__
#define __CSV_Y__

#include <buffered_file.y>
#include <utf8.y>

#define CSV_FIELD 1
#define CSV_EOF 0
#define CSV_IO_ERROR -1
#define CSV_SHORT_BUFFER -2
#define CSV_INVALID -3
#define CSV_FIELD_TOO_LONG -4
#define CSV_FIELD_MAX_BYTES 1024

class CsvReader{
    BufferedFileReader source;
    int plain_stops[256];
    int quoted_stops[256];
    int field_bytes[CSV_FIELD_MAX_BYTES];
    int field_points[CSV_FIELD_MAX_BYTES];
    int pending;
    int staged_length;
    int staged_row_end;
    int previous_row_end;
    int after_comma;
    int at_eof;
    int failure;

    void reset(){
        pending=0;
        staged_length=0;
        staged_row_end=0;
        previous_row_end=0;
        after_comma=0;
        at_eof=0;
        failure=0;
    }

    void init(){
        source.init();
        this.reset();
    }

    int open(int path[4096], int count){
        int status;status=source.open(path,count);
        if(status!=0){return status;}
        this.reset();
        int i;
        for(i=0;i<256;i++){plain_stops[i]=0;quoted_stops[i]=0;}
        plain_stops[10]=1;plain_stops[13]=1;plain_stops[34]=1;plain_stops[44]=1;
        quoted_stops[34]=1;
        return 0;
    }

    // Handle the optional UTF-8 byte-order mark used by some spreadsheet exports.
    int open_with_bom(int path[4096], int count){
        if(this.open(path,count)!=0){return CSV_IO_ERROR;}
        int first;first=source.peek();
        if(first==BUFFERED_FILE_ERROR){this.close();return CSV_IO_ERROR;}
        if(first!=239){return 0;}
        source.get();
        int second;int third;
        second=source.get();third=source.get();
        if(second==187 && third==191){return 0;}
        if(source.seek(0,SEEK_START)==0){return 0;}
        this.close();
        return CSV_IO_ERROR;
    }

    int close(){
        int status;status=source.close();
        this.reset();
        return status;
    }

    int row_ended(){
        return previous_row_end;
    }

    int end_field(int delimiter, int count){
        if(delimiter==BUFFERED_FILE_ERROR){return CSV_IO_ERROR;}
        if(delimiter==13){
            int next_byte;next_byte=source.peek();
            if(next_byte==BUFFERED_FILE_ERROR){return CSV_IO_ERROR;}
            if(next_byte==10){source.get();}
        }else{
            if(delimiter!=44 && delimiter!=10 && delimiter!=BUFFERED_FILE_EOF){
                return CSV_INVALID;
            }
        }
        staged_length=utf8_decode(field_bytes,count,field_points,CSV_FIELD_MAX_BYTES);
        if(staged_length<0){return CSV_INVALID;}
        after_comma=0;
        staged_row_end=1;
        if(delimiter==44){after_comma=1;staged_row_end=0;}
        if(delimiter==BUFFERED_FILE_EOF){at_eof=1;}
        pending=1;
        return CSV_FIELD;
    }

    int read_quoted(){
        int count;int byte;int size;count=0;
        int delimiter[1];
        while(1==1){
            size=source.read_until(&field_bytes[count],CSV_FIELD_MAX_BYTES-count,quoted_stops,delimiter);
            if(size==BUFFERED_FILE_FULL){return CSV_FIELD_TOO_LONG;}
            if(size<0){return CSV_IO_ERROR;}
            if(delimiter[0]==BUFFERED_FILE_EOF){return CSV_INVALID;}
            count+=size;
            byte=source.get();
            if(byte!=34){return this.end_field(byte,count);}
            if(count==CSV_FIELD_MAX_BYTES){return CSV_FIELD_TOO_LONG;}
            field_bytes[count]=34;
            count++;
        }
        return CSV_INVALID;
    }

    int stage(){
        if(at_eof!=0){return CSV_EOF;}
        int byte;byte=source.peek();
        if(byte==BUFFERED_FILE_ERROR){return CSV_IO_ERROR;}
        if(byte==BUFFERED_FILE_EOF && after_comma==0){at_eof=1;return CSV_EOF;}
        if(byte==34){source.get();return this.read_quoted();}
        int count;int delimiter[1];
        count=source.read_until(field_bytes,CSV_FIELD_MAX_BYTES,plain_stops,delimiter);
        if(count==BUFFERED_FILE_FULL){return CSV_FIELD_TOO_LONG;}
        if(count<0){return CSV_IO_ERROR;}
        return this.end_field(delimiter[0],count);
    }

    // Return 1 per field, even when empty. A short buffer retains that field.
    // On success length[0] counts Unicode scalars and output is zero-terminated.
    int next(int output[1025], int capacity, int length[1]){
        if(capacity<1){return CSV_IO_ERROR;}
        if(failure!=0){return failure;}
        if(pending==0){
            int status;status=this.stage();
            if(status<=0){
                if(status<0){failure=status;}
                return status;
            }
        }
        if(capacity<=staged_length){return CSV_SHORT_BUFFER;}
        int i;
        for(i=0;i<staged_length;i++){output[i]=field_points[i];}
        output[staged_length]=0;
        length[0]=staged_length;
        previous_row_end=staged_row_end;
        pending=0;
        return CSV_FIELD;
    }
};

#endif
