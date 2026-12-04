#include "remote_desktop_protocol.y"
#include <stdio.y>

#define HOST_IDLE 0
#define HOST_HELLO 1
#define HOST_CONFIRM 2
#define HOST_ACTIVE 3
#define HOST_IMAGE 4

class AttendedDesktopHost{
    TcpListener listener;
    AdminSession session;
    int key[32];
    int state;
    int deadline;
    int image[3];
    ByteBuffer bytes;
    int offset;
    int sent_phase;
    Crc32 checksum;

    int open(int port){
        int unused[1];int local[10]="127.0.0.1";
        listener.init();bytes.init();
        if(admin_load_token(1,key)!=0 || listener.listen(local,9,port)!=0){return -1;}
        if(listener.set_accept_timeout(1)!=0 || desktop_call(DESKTOP_OPEN,DESKTOP_HOST,unused,0)!=0){
            listener.close();return -1;
        }
        int ready[16]="Listening on ";
        print_str(ready,16);println_int(listener.local_port());flush_stdout();
        return 0;
    }

    void disconnect(){
        int unused[1];
        desktop_call(DESKTOP_HOST_STATE,0,unused,0);
        if(state!=HOST_IDLE){session.close();}
        state=HOST_IDLE;
    }

    void reject(int status){
        session.send_status(status);
        this.disconnect();
    }

    void new_client(){
        int handle;handle=listener.accept();
        if(handle<=0){return;}
        session.init();
        state=HOST_HELLO;
        if(session.wire.adopt(handle)!=0 || session.wire.stream.set_nonblocking(1)!=0){
            this.disconnect();return;
        }
        deadline=monotonic_millis()+ADMIN_TIMEOUT;
    }

    void hello(){
        int request[34];int length[1];int status;
        status=session.wire.receive_frame_for(request,34,length,0);
        if(status==FRAME_TIMEOUT){return;}
        if(status!=1){this.disconnect();return;}
        if(length[0]!=34 || request[0]!=ADMIN_VERSION){this.reject(ADMIN_BAD_REQUEST);return;}
        int i;int difference;difference=0;
        for(i=0;i<32;i++){difference=difference|(request[i+2]^key[i]);}
        if(difference!=0){this.reject(ADMIN_UNAUTHORIZED);return;}
        if(request[1]==DESK_STATUS){this.reject(ADMIN_OK);return;}
        if(request[1]!=DESK_CONNECT){this.reject(ADMIN_BAD_REQUEST);return;}
        int unused[1];
        if(desktop_call(DESKTOP_HOST_STATE,1,unused,0)!=0 || session.send_status(DESK_CONFIRM)!=1){
            this.disconnect();return;
        }
        state=HOST_CONFIRM;
        deadline=monotonic_millis()+DESK_APPROVAL_TIME;
    }

    void confirm(int event){
        int data[1];int length[1];int arrival;
        arrival=session.wire.receive_frame_for(data,1,length,0);
        if(arrival!=FRAME_TIMEOUT){this.disconnect();return;}
        if(event!=DESKTOP_LOCAL_ALLOW){return;}
        if(desktop_call(DESKTOP_HOST_STATE,2,data,0)!=0){return;}
        data[0]=desktop_call(DESKTOP_PERMISSION,0,data,0);
        if(session.send_status(ADMIN_OK)!=1 || session.send_values(data,1)!=1){this.disconnect();return;}
        state=HOST_ACTIVE;
        deadline=monotonic_millis()+ADMIN_TRANSFER_TIMEOUT;
    }

    void request(){
        int frame[32];int length[1];int arguments[4];int result;
        result=session.wire.receive_frame_for(frame,32,length,0);
        if(result==FRAME_TIMEOUT){return;}
        if(result!=1 || session.decode_values(frame,length[0],arguments,4)!=0){
            this.disconnect();return;
        }
        deadline=monotonic_millis()+ADMIN_TRANSFER_TIMEOUT;
        if(arguments[0]==DESK_INPUT){
            desktop_call(DESKTOP_INPUT,0,&arguments[1],3);
            return;
        }
        if(arguments[0]!=DESK_FRAME){this.disconnect();return;}
        result=desktop_call(DESKTOP_CAPTURE,0,image,3);
        if(result<0 || valid_desktop_image(image)!=1){
            if(session.send_status(ADMIN_UNAVAILABLE)!=1){this.disconnect();}
            return;
        }
        if(result==1 && arguments[1]==1){
            if(session.send_status(DESK_UNCHANGED)!=1){this.disconnect();}
            return;
        }
        if(session.send_status(ADMIN_OK)!=1){this.disconnect();return;}
        state=HOST_IMAGE;sent_phase=0;offset=0;checksum.init();
        deadline=monotonic_millis()+DESK_FRAME_TIME;
    }

    int prepare_frame(){
        if(sent_phase==0){sent_phase=1;return session.queue_values(image,3);}
        if(offset==image[2]){
            int result[1];result[0]=checksum.digest();
            sent_phase=2;
            return session.queue_values(result,1);
        }
        int size;size=image[2]-offset;
        if(size>DESK_CHUNK){size=DESK_CHUNK;}
        if(bytes.handle==0 && bytes.open(DESK_CHUNK)!=0){return -1;}
        if(bytes.resize(0)!=0 || desktop_buffer_call(DESKTOP_APPEND_CAPTURE,offset,bytes.handle,size)!=size ||
           checksum.update_buffer(bytes.handle,0,size)!=size ||
           session.wire.prepare_buffer(bytes.handle,0,size)!=0){return -1;}
        offset+=size;
        return 0;
    }

    void send_image(){
        int frame;int wrote;
        for(frame=0;frame<32;frame++){
            if(session.wire.queued==0 && this.prepare_frame()!=0){this.disconnect();return;}
            wrote=session.wire.flush_frame();
            if(wrote==FRAME_TIMEOUT){return;}
            if(wrote!=1){this.disconnect();return;}
            if(sent_phase==2){
                state=HOST_ACTIVE;deadline=monotonic_millis()+ADMIN_TRANSFER_TIMEOUT;return;
            }
        }
    }

    void run(){
        int data[3];int event;
        event=desktop_call(DESKTOP_POLL,0,data,3);
        while(event>=0){
            if(event==DESKTOP_LOCAL_STOP || (state!=HOST_IDLE && monotonic_millis()>deadline)){
                this.disconnect();
            }
            if(state==HOST_IDLE){this.new_client();}
            else if(state==HOST_HELLO){this.hello();}
            else if(state==HOST_CONFIRM){this.confirm(event);}
            else if(state==HOST_ACTIVE){this.request();}
            else{this.send_image();}
            sleep_millis(2);
            event=desktop_call(DESKTOP_POLL,0,data,3);
        }
        this.disconnect();
        desktop_call(DESKTOP_CLOSE,0,data,0);
        if(bytes.handle>0){bytes.close();}
        listener.close();
    }
};

AttendedDesktopHost host;
int port;port=admin_port(0);
if(args_count()!=2 || port<0 || host.open(port)!=0){
    int usage[96]="usage: Windows native desktop-host PORT TOKEN_FILE";
    print_error(usage,96);print_error_char(10);exit_process(2);
}
host.run();
