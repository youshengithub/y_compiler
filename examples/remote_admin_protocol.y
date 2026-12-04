#ifndef __REMOTE_ADMIN_PROTOCOL_Y__
#define __REMOTE_ADMIN_PROTOCOL_Y__

#include <file.y>
#include <framed_tcp.y>
#include <string.y>
#include <binary.y>

#define ADMIN_VERSION 1
#define ADMIN_TOKEN_SIZE 32
#define ADMIN_REQUEST_SIZE 34
#define ADMIN_TIMEOUT 5000
#define ADMIN_MAX_BYTES 8388608
#define ADMIN_NAME_POINTS 255
#define ADMIN_PATH_POINTS 768
#define ADMIN_PATH_BYTES 3072
#define ADMIN_TEXT_BYTES 960
#define ADMIN_PATH_DEPTH 8
#define ADMIN_LIST_LIMIT 256
#define ADMIN_INBOX_LIMIT 16
#define ADMIN_TRANSFER_TIMEOUT 180000
#define ADMIN_TRANSFER_BURST 64
#define ADMIN_TEXT_LIMIT 240
#define ADMIN_NOTES_LIMIT 16
#define ADMIN_ROLE_OPERATOR 1
#define ADMIN_ROLE_VIEWER 2

#define ADMIN_STATUS 1
#define ADMIN_FILE 2
#define ADMIN_IMAGE 3
#define ADMIN_CRC32 4
#define ADMIN_LIST 5
#define ADMIN_INFO 6
#define ADMIN_GET 7
#define ADMIN_PUT 8
#define ADMIN_HEALTH 9
#define ADMIN_CHECK 10
#define ADMIN_JOB_START 11
#define ADMIN_JOB_STATUS 12
#define ADMIN_JOB_CANCEL 13
#define ADMIN_TREE 14
#define ADMIN_DIAGNOSTICS 15
#define ADMIN_AUDIT 16
#define ADMIN_NOTE_POST 17
#define ADMIN_NOTE_LIST 18
#define ADMIN_TEXT_PREVIEW 19

#define ADMIN_OK 0
#define ADMIN_BAD_REQUEST 1
#define ADMIN_UNAUTHORIZED 2
#define ADMIN_UNAVAILABLE 3
#define ADMIN_BAD_NAME 4
#define ADMIN_TOO_LARGE 5
#define ADMIN_BAD_TRANSFER 6
#define ADMIN_DISABLED 7
#define ADMIN_FULL 8
#define ADMIN_TRUNCATED 9
#define ADMIN_BUSY 10
#define ADMIN_PREVIEW_LIMIT 11
#define ADMIN_FORBIDDEN 12
#define ADMIN_CANCELLED 13

int admin_valid_name(int name[256],int length){
    if(length<1 || length>ADMIN_NAME_POINTS || name[0]==46 ||
       name[length-1]==46 || name[length-1]==32){return 0;}
    int i;int point;
    for(i=0;i<length;i++){
        point=name[i];
        if(point<32 || (point>=127 && point<=159) ||
           point==34 || point==42 || point==47 || point==58 || point==60 || point==62 ||
           point==63 || point==92 || point==124){return 0;}
    }
    return 1;
}

int admin_valid_relative(int path[769],int length,int root_allowed){
    if(length==0){return root_allowed;}
    if(length<0 || length>ADMIN_PATH_POINTS){return 0;}
    int start;int end;int parts;
    start=0;parts=0;
    for(end=0;end<=length;end++){
        if(end==length || path[end]==47){
            parts++;
            if(parts>ADMIN_PATH_DEPTH || admin_valid_name(&path[start],end-start)!=1){return 0;}
            start=end+1;
        }
    }
    return 1;
}

int admin_named_action(int action){
    if(action==ADMIN_INFO || action==ADMIN_GET || action==ADMIN_CHECK || action==ADMIN_JOB_START ||
       action==ADMIN_TREE || action==ADMIN_TEXT_PREVIEW){return 1;}
    return 0;
}

int admin_viewer_action(int action){
    if(action==ADMIN_STATUS || action==ADMIN_FILE || action==ADMIN_IMAGE || action==ADMIN_CRC32 ||
       action==ADMIN_LIST || action==ADMIN_INFO || action==ADMIN_GET || action==ADMIN_HEALTH ||
       action==ADMIN_CHECK || action==ADMIN_TREE || action==ADMIN_DIAGNOSTICS ||
       action==ADMIN_TEXT_PREVIEW){return 1;}
    return 0;
}

int admin_safe_text_point(int point,int lines){
    if(lines==1 && (point==9 || point==10)){return 1;}
    if(point<32 || (point>=127 && point<=159) ||
       (point>=8234 && point<=8238) || (point>=8294 && point<=8297)){return 0;}
    return 1;
}

int admin_safe_text(int text[241],int length,int lines){
    if(length<0 || length>ADMIN_TEXT_LIMIT){return 0;}
    int i;
    for(i=0;i<length;i++){if(admin_safe_text_point(text[i],lines)!=1){return 0;}}
    return 1;
}

void admin_error_text(int status,int message[96]){
    if(status==ADMIN_UNAUTHORIZED){int text[32]="authentication failed";strcpy(message,text,32);return;}
    if(status==ADMIN_UNAVAILABLE){int text[32]="resource unavailable";strcpy(message,text,32);return;}
    if(status==ADMIN_BAD_NAME){int text[48]="invalid shared file name";strcpy(message,text,48);return;}
    if(status==ADMIN_TOO_LARGE){int text[40]="file exceeds the transfer limit";strcpy(message,text,40);return;}
    if(status==ADMIN_BAD_TRANSFER){int text[48]="transfer interrupted or checksum failed";strcpy(message,text,48);return;}
    if(status==ADMIN_DISABLED){int text[48]="operation is disabled on this server";strcpy(message,text,48);return;}
    if(status==ADMIN_FULL){int text[48]="server inbox is full";strcpy(message,text,48);return;}
    if(status==ADMIN_TRUNCATED){int text[48]="listing reached its entry limit";strcpy(message,text,48);return;}
    if(status==ADMIN_BUSY){int text[48]="service is busy; try again shortly";strcpy(message,text,48);return;}
    if(status==ADMIN_PREVIEW_LIMIT){int text[48]="preview reached its character limit";strcpy(message,text,48);return;}
    if(status==ADMIN_FORBIDDEN){int text[48]="operation requires an operator key";strcpy(message,text,48);return;}
    if(status==ADMIN_CANCELLED){int text[32]="transfer cancelled";strcpy(message,text,32);return;}
    int text[32]="request failed";strcpy(message,text,32);
}

int admin_parse_port(int text[6],int length){
    int parsed[1];int i;
    if(length<=0){return -1;}
    for(i=0;i<length;i++){if(is_digit(text[i])!=1){return -1;}}
    if(parse_int(text,length,parsed)!=1 || parsed[0]>65535){return -1;}
    return parsed[0];
}

int admin_port(int argument){
    int text[6];int length;
    length=read_arg(argument,text,6);
    return admin_parse_port(text,length);
}

int admin_load_token_file(int path[1024],int length,int token[32]){
    if(length<=0 || file_path_kind(path,length)!=PATH_FILE){return -1;}
    File input;input.init();
    if(input.open(path,length,FILE_READ_REGULAR)!=0){return -1;}
    int count;int extra[1];int more;
    count=input.read(token,ADMIN_TOKEN_SIZE);
    more=input.read(extra,1);
    if(input.close()!=0 || count!=ADMIN_TOKEN_SIZE || more!=0){return -1;}
    return 0;
}

int admin_load_token(int argument,int token[32]){
    int path[1024];int length;
    length=read_arg(argument,path,1024);
    return admin_load_token_file(path,length,token);
}

class AdminSession{
    FramedTcpStream wire;

    void init(){wire.init();}

    int dial(int port){
        int local[10]="127.0.0.1";
        if(wire.connect_for(local,9,port,ADMIN_TIMEOUT)!=0){return -1;}
        return wire.set_write_timeout(ADMIN_TIMEOUT);
    }

    int adopt(int handle){
        if(wire.adopt(handle)!=0){return -1;}
        return wire.set_write_timeout(ADMIN_TIMEOUT);
    }

    int request(int action,int token[32]){
        int message[34];int i;
        message[0]=ADMIN_VERSION;
        message[1]=action;
        for(i=0;i<ADMIN_TOKEN_SIZE;i++){message[2+i]=token[i];}
        return wire.send_frame(message,ADMIN_REQUEST_SIZE);
    }

    int send_status(int status){
        int message[2];
        message[0]=ADMIN_VERSION;
        message[1]=status;
        return wire.send_frame(message,2);
    }

    int read_status(){
        return this.read_status_for(ADMIN_TIMEOUT);
    }

    int read_status_for(int milliseconds){
        int message[2];int size[1];
        if(wire.receive_frame_for(message,2,size,milliseconds)!=1 || size[0]!=2 ||
           message[0]!=ADMIN_VERSION){return -1;}
        return message[1];
    }

    int receive(int data[4096],int capacity,int size[1]){
        return wire.receive_frame_for(data,capacity,size,ADMIN_TIMEOUT);
    }

    int send(int data[4096],int count){return wire.send_frame(data,count);}

    int queue_values(int values[6],int count){
        BinaryBuffer packet;packet.init();
        int data[48];int length;int i;
        if(count<1 || count>6){return -1;}
        for(i=0;i<count;i++){
            if(packet.write_int(values[i],8,BYTE_ORDER_BIG)!=1){return -1;}
        }
        length=packet.copy_to(data,48);
        if(length!=count*8){return -1;}
        return wire.prepare_frame(data,length);
    }

    int send_values(int values[6],int count){
        if(this.queue_values(values,count)!=0){return -1;}
        return wire.flush_frame();
    }

    int decode_values(int data[48],int length,int values[6],int count){
        if(count<1 || count>6 || length!=count*8){return -1;}
        BinaryBuffer packet;packet.init();
        if(packet.assign(data,length)!=length){return -1;}
        int i;int value[1];
        for(i=0;i<count;i++){
            if(packet.read_int(8,BYTE_ORDER_BIG,value)!=1){return -1;}
            values[i]=value[0];
        }
        return 0;
    }

    int read_values(int values[6],int count){
        int data[48];int size[1];
        if(this.receive(data,48,size)!=1){return -1;}
        return this.decode_values(data,size[0],values,count);
    }

    int send_name(int name[256],int length){
        if(admin_valid_name(name,length)!=1){return -1;}
        int bytes[1024];int size;
        size=utf8_encode(name,length,bytes,1024);
        if(size<1){return -1;}
        return this.send(bytes,size);
    }

    // A zero-length frame ends a list; a lone zero byte signals truncation.
    int read_name(int name[256]){
        int bytes[1024];int size[1];int length;
        if(this.receive(bytes,1024,size)!=1){return -1;}
        if(size[0]==0){return 0;}
        if(size[0]==1 && bytes[0]==0){return -2;}
        length=utf8_decode(bytes,size[0],name,256);
        if(admin_valid_name(name,length)!=1){return -1;}
        name[length]=0;
        return length;
    }

    int send_path(int path[769],int length,int root_allowed){
        if(admin_valid_relative(path,length,root_allowed)!=1){return -1;}
        int data[ADMIN_PATH_BYTES];int count;
        count=utf8_encode(path,length,data,ADMIN_PATH_BYTES);
        if(count<0){return -1;}
        return this.send(data,count);
    }

    int decode_path(int data[ADMIN_PATH_BYTES],int count,int path[769],int root_allowed){
        if(count<0 || count>ADMIN_PATH_BYTES){return -1;}
        int length;length=utf8_decode(data,count,path,ADMIN_PATH_POINTS);
        if(admin_valid_relative(path,length,root_allowed)!=1){return -1;}
        path[length]=0;
        return length;
    }

    int read_path(int path[769],int root_allowed){
        int data[ADMIN_PATH_BYTES];int count[1];
        if(this.receive(data,ADMIN_PATH_BYTES,count)!=1){return -1;}
        return this.decode_path(data,count[0],path,root_allowed);
    }

    int send_entry(int name[256],int length,int kind){
        if(admin_valid_name(name,length)!=1 || (kind!=PATH_FILE && kind!=PATH_DIRECTORY)){return -1;}
        int data[1024];int count;
        data[0]=kind;
        count=utf8_encode(name,length,&data[1],1023);
        if(count<1){return -1;}
        return this.send(data,count+1);
    }

    int read_entry(int name[256],int kind[1]){
        int data[1024];int count[1];int length;
        if(this.receive(data,1024,count)!=1){return -1;}
        if(count[0]==0){return 0;}
        if(count[0]==1 && data[0]==0){return -2;}
        if(data[0]!=PATH_FILE && data[0]!=PATH_DIRECTORY){return -1;}
        length=utf8_decode(&data[1],count[0]-1,name,ADMIN_NAME_POINTS);
        if(admin_valid_name(name,length)!=1){return -1;}
        name[length]=0;kind[0]=data[0];
        return length;
    }

    int send_text(int points[241],int length,int lines){
        if(admin_safe_text(points,length,lines)!=1){return -1;}
        int data[ADMIN_TEXT_BYTES];int count;
        count=utf8_encode(points,length,data,ADMIN_TEXT_BYTES);
        if(count<0){return -1;}
        return this.send(data,count);
    }

    int decode_text(int data[ADMIN_TEXT_BYTES],int count,int points[241],int lines){
        if(count<0 || count>ADMIN_TEXT_BYTES){return -1;}
        int length;length=utf8_decode(data,count,points,ADMIN_TEXT_LIMIT);
        if(admin_safe_text(points,length,lines)!=1){return -1;}
        points[length]=0;
        return length;
    }

    int read_text(int points[241],int lines){
        int data[ADMIN_TEXT_BYTES];int count[1];
        if(this.receive(data,ADMIN_TEXT_BYTES,count)!=1){return -1;}
        return this.decode_text(data,count[0],points,lines);
    }

    int close(){return wire.close();}
};

#endif
