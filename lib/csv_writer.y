#ifndef __CSV_WRITER_Y__
#define __CSV_WRITER_Y__

#include <csv.y>
#include <atomic_file.y>

class CsvWriter{
    AtomicFile output;
    int active;
    int row_started;
    int ready;
    int broken;
    private int separator;

    void init(){
        if(active!=0){return;}
        output.init();
        active=0;
        row_started=0;
        ready=0;
        broken=0;
    }

    int begin(int path[], int length){
        if(active!=0 || length<1 || length>len(path) || output.begin(path,length)!=0){return CSV_IO_ERROR;}
        active=1;
        row_started=0;
        ready=0;
        broken=0;
        separator=44;
        return 0;
    }

    // Write a UTF-8 byte-order mark to the unpublished staging file.
    int begin_with_bom(int path[], int length){
        if(this.begin(path,length)!=0){return CSV_IO_ERROR;}
        int mark[3];mark[0]=239;mark[1]=187;mark[2]=191;
        if(this.append_bytes(mark,3)==0){return 0;}
        this.abort();
        return CSV_IO_ERROR;
    }

    int begin(text path,bool bom=false){
        int count=len(path);
        if(count==0 || count>1023){return CSV_IO_ERROR;}
        int location[1024];
        for(auto index,auto point in path){
            if(point==0){return CSV_IO_ERROR;}
            location[index]=point;
        }
        if(bom){return this.begin_with_bom(location,count);}
        return this.begin(location,count);
    }

    int begin(text path,bool bom,int delimiter){
        if(!valid_csv_delimiter(delimiter)){return CSV_INVALID;}
        int status=this.begin(path,bom);
        if(status==0){separator=delimiter;}
        return status;
    }

    int append_bytes(int data[], int count){
        if(count<0 || count>len(data)){return CSV_INVALID;}
        if(output.write(data,count)!=count){
            broken=1;
            return CSV_IO_ERROR;
        }
        return 0;
    }

    // Invalid input leaves the current row intact. An I/O error requires abort.
    int write_field(int points[], int count){
        if(active==0 || ready!=0 || broken!=0){return CSV_IO_ERROR;}
        if(count>CSV_FIELD_MAX_BYTES){return CSV_FIELD_TOO_LONG;}
        if(count<0 || count>len(points)){return CSV_INVALID;}
        int raw[CSV_FIELD_MAX_BYTES];
        int bytes;bytes=utf8_encode(points,count,raw,CSV_FIELD_MAX_BYTES);
        if(bytes==UTF8_SHORT_BUFFER){return CSV_FIELD_TOO_LONG;}
        if(bytes<0){return CSV_INVALID;}

        int quoted;quoted=0;
        if(bytes==0){quoted=1;}
        int i;int byte;
        for(i=0;i<bytes && quoted==0;i++){
            byte=raw[i];
            if(byte==34 || byte==separator || byte==13 || byte==10){quoted=1;}
        }
        int escaped[2051];
        int at;at=0;
        if(row_started!=0){escaped[at]=separator;at++;}
        if(quoted!=0){escaped[at]=34;at++;}
        for(i=0;i<bytes;i++){
            byte=raw[i];
            escaped[at]=byte;at++;
            if(byte==34){escaped[at]=34;at++;}
        }
        if(quoted!=0){escaped[at]=34;at++;}
        if(this.append_bytes(escaped,at)!=0){return CSV_IO_ERROR;}
        row_started=1;
        return 0;
    }

    int write_field(text value){
        if(active==0 || ready!=0 || broken!=0){return CSV_IO_ERROR;}
        int count=len(value);
        if(count>CSV_FIELD_MAX_BYTES){return CSV_FIELD_TOO_LONG;}
        int points[CSV_FIELD_MAX_BYTES];
        for(auto index,auto point in value){points[index]=point;}
        return this.write_field(points,count);
    }

    int end_row(){
        if(active==0 || ready!=0 || broken!=0){return CSV_IO_ERROR;}
        int newline[3];
        if(row_started==0){
            int empty[4];empty[0]=34;empty[1]=34;empty[2]=13;empty[3]=10;
            if(this.append_bytes(empty,4)!=0){return CSV_IO_ERROR;}
        }else{
            newline[0]=13;newline[1]=10;
            if(this.append_bytes(newline,2)!=0){return CSV_IO_ERROR;}
        }
        row_started=0;
        return 0;
    }

    int commit(){
        if(active==0 || broken!=0){return CSV_IO_ERROR;}
        if(row_started!=0 && this.end_row()!=0){return CSV_IO_ERROR;}
        ready=1;
        if(output.commit()!=0){return CSV_IO_ERROR;}
        active=0;
        return 0;
    }

    int abort(){
        int status;status=output.abort();
        if(status==0){active=0;}
        return status;
    }
};

#endif
