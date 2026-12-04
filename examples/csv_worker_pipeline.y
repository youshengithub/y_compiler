#include <byte_pipe.y>
#include <csv_writer.y>
#include <base64.y>
#include <system.y>
#include <process.y>

BytePipe messages;
int source_path[1024];int source_count;

int read_bytes(int ignored){
    File source;source.init();
    int status;status=-1;
    if(source.open(source_path,source_count,FILE_READ)==0){
        int data[255];int length;length=source.read(data,255);
        while(length>0){
            if(messages.send(data,length)!=1){length=-1;break;}
            length=source.read(data,255);
        }
        if(source.close()==0 && length==0){status=0;}
    }
    messages.seal();
    return status;
}

int destination[1024];int destination_count;
source_count=read_arg(0,source_path,1024);
destination_count=read_arg(1,destination,1024);
if(args_count()!=2 || source_count<1 || destination_count<1){exit_process(2);}
if(messages.init()!=0){exit_process(3);}

CsvWriter writer;writer.init();
if(writer.begin(destination,destination_count)!=0){messages.seal();messages.close();exit_process(3);}
int header[7]="base64";
if(writer.write_field(header,6)!=0 || writer.end_row()!=0){
    writer.abort();messages.seal();messages.close();exit_process(3);
}

Thread worker;worker.init();
if(worker.start(&read_bytes,0)!=0){
    writer.abort();messages.seal();messages.close();exit_process(3);
}
int data[255];int encoded[341];int size[1];int result[1];
int state;int length;int joined;joined=1;
state=messages.receive_for(data,255,size,50);
while(state!=0){
    if(state==BYTE_MESSAGE_WAIT){
        if(joined==1){joined=worker.try_join(result);}
        if(joined!=1){messages.seal();}
    }else{
        if(state!=1){break;}
        length=base64_encode(data,size[0],encoded,341);
        if(length<0 || writer.write_field(encoded,length)!=0 || writer.end_row()!=0){
            state=-1;break;
        }
    }
    state=messages.receive_for(data,255,size,50);
}

if(state!=0){messages.seal();}
if(joined==1){joined=worker.join(result);}
messages.close();
if(state!=0 || joined!=0 || result[0]!=0){writer.abort();exit_process(4);}
if(writer.commit()!=0){writer.abort();exit_process(4);}
