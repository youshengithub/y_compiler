#include <csv_writer.y>
#include <string_map.y>
#include <system.y>
#include <process.y>

// Usage: input.csv output.csv column [--bom], with a zero-based column.
int input_path[1024];int output_path[1024];int column_arg[32];
int input_length;int output_length;int column_length;
input_length=read_arg(0,input_path,1024);
output_length=read_arg(1,output_path,1024);
column_length=read_arg(2,column_arg,32);
int selected[1];int arguments;arguments=args_count();
if((arguments!=3 && arguments!=4) || input_length<=0 || output_length<=0 || column_length<=0 ||
   parse_int(column_arg,column_length,selected)!=1 || selected[0]<0){
    exit_process(2);
}
if(arguments==4){
    int flag[8];int bom[8]="--bom";
    if(read_arg(3,flag,8)!=5 || strcmp(flag,bom,8)!=0){exit_process(2);}
}

CsvReader reader;reader.init();
if(reader.open_with_bom(input_path,input_length)!=0){exit_process(3);}
StringIntMap counts;counts.init();

int field[1025];int length[1];int value[1];
int status;int column;int header;
column=0;header=1;
status=reader.next(field,1025,length);
while(status==CSV_FIELD){
    if(header==0 && column==selected[0]){
        if(length[0]>STRING_MAP_KEY_LENGTH){reader.close();exit_process(3);}
        if(counts.get(field,length[0],value)==0){value[0]=0;}
        if(value[0]==9223372036854775807 ||
           counts.put(field,length[0],value[0]+1)<0){reader.close();exit_process(3);}
    }
    if(reader.row_ended()!=0){
        if(column<selected[0]){reader.close();exit_process(3);}
        header=0;
        column=0;
    }else{
        column++;
    }
    status=reader.next(field,1025,length);
}
if(reader.close()!=0 || status!=CSV_EOF || header==1){exit_process(3);}

CsvWriter writer;writer.init();
if(arguments==4){status=writer.begin_with_bom(output_path,output_length);}
else{status=writer.begin(output_path,output_length);}
if(status!=0){exit_process(4);}
int key_column[4]="key";int count_column[6]="count";
if(writer.write_field(key_column,3)!=0 || writer.write_field(count_column,5)!=0 ||
   writer.end_row()!=0){writer.abort();exit_process(4);}

int slot;int key[65];int number[21];int key_length;int digit_count;
slot=counts.next_slot(-1);
while(slot>=0){
    key_length=counts.read_entry(slot,key,65,value);
    digit_count=int_to_str_checked(value[0],number,21);
    if(key_length<0 || digit_count<0 || writer.write_field(key,key_length)!=0 ||
       writer.write_field(number,digit_count)!=0 || writer.end_row()!=0){
        writer.abort();exit_process(4);
    }
    slot=counts.next_slot(slot);
}
if(writer.commit()!=0){writer.abort();exit_process(4);}
