#include <event_log.y>
#include <utc_time.y>
#include <utf8.y>
#include <stdio.y>
#include <process.y>

int target[1024];int path_length;path_length=read_arg(0,target,1024);
if(args_count()!=1 || path_length<1){exit_process(2);}
EventLogWriter output;output.init();
EventLogReader input;input.init();
int message[12]="准备完毕🙂";
int bytes[512];int length;length=utf8_encode(message,5,bytes,512);
if(length<0 || output.begin(target,path_length)!=0){exit_process(3);}
if(output.write(0,3,bytes,length)!=length || output.commit()!=0){
    output.abort();exit_process(3);
}
if(input.open(target,path_length)!=0){exit_process(4);}
int metadata[3];int formatted[25];int decoded[512];int points;
UtcDateTime clock;
if(input.next(bytes,512,metadata)!=1 || clock.from_millis(metadata[0])!=0 ||
   clock.format(formatted,25)!=24){input.close();exit_process(4);}
points=utf8_decode(bytes,metadata[2],decoded,512);
if(points<0 || input.next(bytes,512,metadata)!=0 || input.close()!=0){exit_process(4);}
print_str(formatted,24);out(32);outnum(metadata[1]);out(32);print_str(decoded,points);out(10);
