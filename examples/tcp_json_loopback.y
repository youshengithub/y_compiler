#include <framed_tcp.y>
#include <json.y>
#include <json_writer.y>
#include <utf8.y>
#include <thread.y>
#include <process.y>

int encode_number(int key[8], int key_length, int number, int data[4096]){
    JsonWriter writer;writer.init();
    if(writer.begin_object()!=0 || writer.key(key,key_length)!=0 ||
       writer.write_i64(number)!=0 || writer.end_object()!=0){return -1;}
    int text[1024];int length;
    length=writer.copy_to(text,1024);
    if(length<0){return -1;}
    return utf8_encode(text,length,data,4096);
}

int decode_number(int data[4096], int length, int key[8], int key_length, int number[1]){
    int text[4097];int points;
    points=utf8_decode(data,length,text,4097);
    if(points<0){return -1;}
    JsonReader reader;
    if(reader.init(text,points)!=0 || reader.next()!=JSON_OBJECT || reader.next()!=JSON_KEY){
        return -1;
    }
    int label[9];int size;
    size=reader.copy_text(label,9);
    if(size!=key_length){return -1;}
    int i;for(i=0;i<size;i++){if(label[i]!=key[i]){return -1;}}
    int value[1];
    if(reader.next()!=JSON_NUMBER || reader.read_i64(value)!=1 ||
       reader.next()!=JSON_OBJECT_END || reader.next()!=JSON_END){return -1;}
    number[0]=value[0];
    return 0;
}

Semaphore endpoint_ready;endpoint_ready.init(0);
AtomicInt port;port.init(0);
int loopback[46]="127.0.0.1";
int field[8]="数";

int serve(int unused){
    TcpListener listener;listener.init();
    if(listener.listen(loopback,9,0)!=0 || listener.set_accept_timeout(1500)!=0){return -1;}
    port.store(listener.local_port());
    endpoint_ready.release();

    FramedTcpStream session;session.init();
    if(session.adopt(listener.accept())!=0 || session.set_write_timeout(1500)!=0){return -1;}

    int data[4096];int size[1];int value[1];
    if(session.receive_frame_for(data,4096,size,1500)!=1 || decode_number(data,size[0],field,1,value)!=0){
        return -1;
    }
    if(value[0]<-4611686018427387904 || value[0]>4611686018427387903){return -1;}
    int length;length=encode_number(field,1,value[0]*2,data);
    if(length<0 || session.send_frame(data,length)!=1){return -1;}
    if(session.close()!=0 || listener.close()!=0){return -1;}
    return 0;
}

Thread worker;worker.init();
if(worker.start(&serve,0)!=0 || endpoint_ready.acquire_for(1500)!=1){exit_process(1);}
int endpoint[1];port.load(endpoint);
FramedTcpStream client;client.init();
if(client.connect_for(loopback,9,endpoint[0],1500)!=0 ||
   client.set_write_timeout(1500)!=0){exit_process(1);}

int data[4096];int size[1];int result[1];int length;
length=encode_number(field,1,21,data);
if(length<0 || client.send_frame(data,length)!=1 ||
   client.receive_frame_for(data,4096,size,1500)!=1 || decode_number(data,size[0],field,1,result)!=0){
    exit_process(1);
}
if(client.close()!=0 || worker.join(size)!=0 || size[0]!=0){exit_process(1);}
outnum(result[0]);out(10);
endpoint_ready.close();
port.close();
