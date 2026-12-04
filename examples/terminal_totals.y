#include <text_line.y>
#include <arguments.y>
#include <stopwatch.y>
#include <process.y>

ArgumentReader flags;flags.init();
int scale;scale=2;
int argument[16];int option[8]="scale";int size;int token;int parsed[1];
token=flags.next();
if(token!=ARG_END){
    if(token!=ARG_LONG_OPTION || flags.name(argument,16)!=5 || strcmp(argument,option,8)!=0){
        exit_process(2);
    }
    size=flags.take_value(argument,16);
    if(size<0 || parse_int(argument,size,parsed)!=1 || parsed[0]<0 ||
       parsed[0]>18 || flags.next()!=ARG_END){exit_process(2);}
    scale=parsed[0];
}
TextLineReader reader;reader.init(STREAM_STDOUT);
Terminal errors;errors.init(STREAM_STDERR);
Stopwatch elapsed;elapsed.init();
if(elapsed.resume()!=0){exit_process(1);}
int total;total=0;
int line;line=0;
int input_status;int field_status;
int number[1];int rows;rows=0;
input_status=reader.read();
while(input_status!=TEXT_LINE_END){
    line++;
    if(input_status!=TEXT_LINE_READY){
        int message[24]="Line exceeds capacity: ";
        errors.write(message,23);errors.write_int(line);errors.write_char(10);exit_process(3);
    }
    field_status=reader.next_fixed(scale,number);
    while(field_status==TEXT_LINE_READY){
        int value;value=number[0];
        if((value>0 && total>9223372036854775807-value) ||
           (value<0 && total<(-9223372036854775808)-value)){exit_process(4);}
        total+=value;
        rows++;
        field_status=reader.next_fixed(scale,number);
    }
    if(field_status!=TEXT_LINE_END){
        int message[24]="Invalid decimal on line ";
        errors.write(message,24);errors.write_int(line);errors.write_char(10);exit_process(3);
    }
    input_status=reader.read();
}
if(elapsed.pause()<0){exit_process(1);}
int result[32];size=format_fixed(total,scale,result,32);
if(size<1){exit_process(4);}
print_str(result,size);out(32);outnum(rows);out(10);
