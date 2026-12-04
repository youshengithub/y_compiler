#include "remote_desktop_protocol.y"
#include <atomic_file.y>
#include <byte_buffer.y>
#include <stdio.y>

class AttendedDesktopClient{
    AdminSession session;
    int token[32];
    int image[3];
    int permission;
    ByteBuffer frame;
    AtomicFile destination;

    int connect(int port,int action){
        session.init();
        if(admin_load_token(1,token)!=0 || session.dial(port)!=0){return ADMIN_UNAVAILABLE;}
        if(session.request(action,token)!=1){return ADMIN_UNAVAILABLE;}
        int status;status=session.read_status();
        if(status!=DESK_CONFIRM || action!=DESK_CONNECT){return status;}
        int waiting[72]="Waiting for the person at the shared computer to approve this session";
        print_str(waiting,72);println();flush_stdout();
        status=session.read_status_for(DESK_APPROVAL_TIME+2000);
        if(status!=ADMIN_OK){return status;}
        int choice[1];
        if(session.read_values(choice,1)!=0 || choice[0]<0 || choice[0]>1){return ADMIN_BAD_TRANSFER;}
        permission=choice[0];
        return ADMIN_OK;
    }

    int write_bitmap_header(){
        BinaryBuffer header;header.init();
        header.write_int(19778,2,BYTE_ORDER_LITTLE);
        header.write_int(image[2]+54,4,BYTE_ORDER_LITTLE);
        header.write_int(0,4,BYTE_ORDER_LITTLE);
        header.write_int(54,4,BYTE_ORDER_LITTLE);
        header.write_int(40,4,BYTE_ORDER_LITTLE);
        header.write_int(image[0],4,BYTE_ORDER_LITTLE);
        header.write_int(4294967296-image[1],4,BYTE_ORDER_LITTLE);
        header.write_int(1,2,BYTE_ORDER_LITTLE);
        header.write_int(32,2,BYTE_ORDER_LITTLE);
        header.write_int(0,4,BYTE_ORDER_LITTLE);
        header.write_int(image[2],4,BYTE_ORDER_LITTLE);
        int reserved;for(reserved=0;reserved<4;reserved++){header.write_int(0,4,BYTE_ORDER_LITTLE);}
        int data[54];
        if(header.copy_to(data,54)!=54 || destination.write(data,54)!=54){return -1;}
        return 0;
    }

    int receive_pixels(){
        if(frame.handle==0 && frame.open(image[2])!=0){return ADMIN_UNAVAILABLE;}
        if(frame.resize(0)!=0){return ADMIN_UNAVAILABLE;}
        int size[1];int capacity;int offset;
        int expiry;expiry=monotonic_millis()+DESK_FRAME_TIME;
        offset=0;
        while(offset<image[2]){
            capacity=image[2]-offset;
            if(capacity>DESK_CHUNK){capacity=DESK_CHUNK;}
            if(monotonic_millis()>=expiry ||
               session.wire.receive_buffer_until(frame.handle,capacity,size,expiry)!=1 || size[0]<1){
                return ADMIN_BAD_TRANSFER;
            }
            offset+=size[0];
        }
        int digest[1];
        if(session.read_values(digest,1)!=0 || digest[0]<0 || digest[0]!=frame.crc32(0,image[2])){
            return ADMIN_BAD_TRANSFER;
        }
        return ADMIN_OK;
    }

    int display_or_save(int show,int path[1024],int length){
        if(show==0){
            destination.init();
            if(destination.begin(path,length)!=0 || this.write_bitmap_header()!=0 ||
               frame.write_file(destination.staging.handle,0,image[2])!=image[2] ||
               destination.commit()!=0){return ADMIN_UNAVAILABLE;}
            return ADMIN_OK;
        }
        if(desktop_call(DESKTOP_BEGIN_IMAGE,0,image,3)!=0){return ADMIN_UNAVAILABLE;}
        if(desktop_buffer_call(DESKTOP_WRITE_BUFFER,0,frame.handle,image[2])!=image[2]){
            return ADMIN_UNAVAILABLE;
        }
        return desktop_call(DESKTOP_PRESENT,0,image,0);
    }

    int receive_frame(int show,int unchanged,int path[1024],int length){
        int request[4];request[0]=DESK_FRAME;
        request[1]=unchanged;
        if(session.send_values(request,4)!=1){return ADMIN_BAD_TRANSFER;}
        int status;status=session.read_status();
        if(status!=ADMIN_OK){return status;}
        if(session.read_values(image,3)!=0 || valid_desktop_image(image)!=1){return ADMIN_BAD_TRANSFER;}
        status=this.receive_pixels();
        if(status!=ADMIN_OK){return status;}
        return this.display_or_save(show,path,length);
    }

    int view(){
        int unused[1];int input[3];int message[4];
        if(desktop_call(DESKTOP_OPEN,DESKTOP_VIEWER,unused,0)!=0){return ADMIN_UNAVAILABLE;}
        desktop_call(DESKTOP_PERMISSION,permission,unused,0);
        int frame_at;int visible;int event;int status;int frame_started;int wait;
        frame_at=0;visible=0;status=ADMIN_OK;
        event=desktop_call(DESKTOP_POLL,0,input,3);
        while(event>=0){
            if(permission==1 && visible==1 && event>=DESKTOP_MOUSE_MOVE && event<=DESKTOP_KEY){
                message[0]=DESK_INPUT;message[1]=input[0];message[2]=input[1];message[3]=input[2];
                if(session.send_values(message,4)!=1){status=ADMIN_BAD_TRANSFER;break;}
            }
            if(monotonic_millis()>=frame_at){
                frame_started=monotonic_millis();
                status=this.receive_frame(1,visible,unused,0);
                if(status!=ADMIN_OK && status!=ADMIN_UNAVAILABLE && status!=DESK_UNCHANGED){break;}
                unused[0]=0;
                if(status==DESK_UNCHANGED){unused[0]=1;}
                if(status==ADMIN_OK || status==DESK_UNCHANGED){visible=1;}
                else{visible=0;}
                desktop_call(DESKTOP_FRAME_TIMING,monotonic_millis()-frame_started,unused,1);
                status=ADMIN_OK;
                frame_at=monotonic_millis()+180;
            }
            wait=frame_at-monotonic_millis();
            if(wait<0){wait=0;}
            event=desktop_call(DESKTOP_WAIT,wait,input,3);
        }
        desktop_call(DESKTOP_CLOSE,0,unused,0);
        return status;
    }
};

int help[112]="usage: Windows native desktop-client PORT TOKEN_FILE status | snapshot OUTPUT.bmp | view";
int action[16];int status_name[8]="status";int view_name[8]="view";int snapshot_name[12]="snapshot";
int port;port=admin_port(0);
int size;size=read_arg(2,action,16);
int view;int snapshot;int check;
view=0;snapshot=0;check=0;
if(size==4 && strcmp(action,view_name,8)==0){view=1;}
if(size==8 && strcmp(action,snapshot_name,12)==0){snapshot=1;}
if(size==6 && strcmp(action,status_name,8)==0){check=1;}
if(port<=0 || (view==0 && snapshot==0 && check==0) || args_count()!=3+snapshot){
    print_error(help,112);print_error_char(10);exit_process(2);
}
AttendedDesktopClient client;
int status;int command;
command=DESK_CONNECT;
if(check==1){command=DESK_STATUS;}
status=client.connect(port,command);
if(status==ADMIN_OK && check==1){
    int ready[48]="authenticated desktop host is ready";
    print_str(ready,48);println();
}
if(status==ADMIN_OK && snapshot==1){
    int path[1024];size=read_arg(3,path,1024);
    if(size<1){status=ADMIN_BAD_NAME;}
    else{status=client.receive_frame(0,0,path,size);}
    client.destination.abort();
    if(status==ADMIN_OK){
        int saved[16]="verified ";
        print_str(saved,16);print_int(client.image[0]);out(120);println_int(client.image[1]);
    }
}
if(status==ADMIN_OK && view==1){status=client.view();}
if(client.frame.handle>0){client.frame.close();}
client.session.close();
if(status!=ADMIN_OK){
    int error[96];admin_error_text(status,error);
    print_error(error,96);print_error_char(10);exit_process(1);
}
