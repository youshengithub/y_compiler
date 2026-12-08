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

bool valid_csv_delimiter(int delimiter) {
    return delimiter>0 && delimiter<128 && delimiter!=10 && delimiter!=13 && delimiter!=34;
}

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
    int after_comma; // Tracks the active field delimiter.
    int at_eof;
    int failure;
    private int separator;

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
        if(source.handle!=0){return;}
        source.init();
        this.reset();
    }

    int open(int path[], int count){
        if(count<1 || count>len(path)){return CSV_IO_ERROR;}
        int status;status=source.open(path,count);
        if(status!=0){return status;}
        this.reset();
        int i;
        for(i=0;i<256;i++){plain_stops[i]=0;quoted_stops[i]=0;}
        separator=44;
        plain_stops[10]=1;plain_stops[13]=1;plain_stops[34]=1;plain_stops[separator]=1;
        quoted_stops[34]=1;
        return 0;
    }

    // Handle the optional UTF-8 byte-order mark used by some spreadsheet exports.
    int open_with_bom(int path[], int count){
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

    int open(text path,bool bom=false){
        int count=len(path);
        if(count==0 || count>4096){return CSV_IO_ERROR;}
        int location[4096];
        for(auto index,auto point in path){
            if(point==0){return CSV_IO_ERROR;}
            location[index]=point;
        }
        if(bom){return this.open_with_bom(location,count);}
        return this.open(location,count);
    }

    int open(text path,bool bom,int delimiter){
        if(!valid_csv_delimiter(delimiter)){return CSV_INVALID;}
        int status=this.open(path,bom);
        if(status!=0){return status;}
        plain_stops[separator]=0;
        separator=delimiter;
        plain_stops[separator]=1;
        return 0;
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
            if(delimiter!=separator && delimiter!=10 && delimiter!=BUFFERED_FILE_EOF){
                return CSV_INVALID;
            }
        }
        staged_length=utf8_decode(field_bytes,count,field_points,CSV_FIELD_MAX_BYTES);
        if(staged_length<0){return CSV_INVALID;}
        after_comma=0;
        staged_row_end=1;
        if(delimiter==separator){after_comma=1;staged_row_end=0;}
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
    int next(int output[], int capacity, int length[]){
        if(capacity<1 || len(length)<1){return CSV_IO_ERROR;}
        if(failure!=0){return failure;}
        if(pending==0){
            int status;status=this.stage();
            if(status<=0){
                if(status<0){failure=status;}
                return status;
            }
        }
        if(capacity<=staged_length || len(output)<=staged_length){return CSV_SHORT_BUFFER;}
        int first=&output[0];
        int size_cell=&length[0];
        if(size_cell>=first && size_cell<=first+staged_length){return CSV_IO_ERROR;}
        if(staged_length>0 && array_move(first,field_points,staged_length)!=staged_length){
            return CSV_IO_ERROR;
        }
        output[staged_length]=0;
        length[0]=staged_length;
        previous_row_end=staged_row_end;
        pending=0;
        return CSV_FIELD;
    }
};

#endif
