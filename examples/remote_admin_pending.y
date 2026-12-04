#ifndef __REMOTE_ADMIN_PENDING_Y__
#define __REMOTE_ADMIN_PENDING_Y__

#include "remote_admin_protocol.y"

#define ADMIN_PENDING_LIMIT 8
#define ADMIN_PENDING_EVENTS 12
#define ADMIN_PENDING_OFFSET 4
#define ADMIN_PENDING_PACKET 3076

class AdminPendingRequests{
    int sockets[ADMIN_PENDING_LIMIT];
    int started[ADMIN_PENDING_LIMIT];
    int deadlines[ADMIN_PENDING_LIMIT];
    int filled[ADMIN_PENDING_LIMIT];
    int actions[ADMIN_PENDING_LIMIT];
    int roles[ADMIN_PENDING_LIMIT];
    int packets[ADMIN_PENDING_LIMIT][ADMIN_PENDING_PACKET];

    int available(){
        int index;
        for(index=0;index<ADMIN_PENDING_LIMIT;index++){
            if(sockets[index]==0){return index;}
        }
        return -1;
    }

    void begin(int index,int handle,int now){
        started[index]=now;
        this.await_frame(index,handle,0,0,now);
    }

    void await_frame(int index,int handle,int action,int role,int now){
        sockets[index]=handle;actions[index]=action;roles[index]=role;
        deadlines[index]=now+ADMIN_TIMEOUT;filled[index]=0;
    }

    int budget(int index,int now){
        return deadlines[index]-now;
    }

    int poll(int index){
        int capacity;capacity=ADMIN_REQUEST_SIZE;
        if(actions[index]==ADMIN_NOTE_POST){capacity=ADMIN_TEXT_BYTES;}
        else if(actions[index]!=0){capacity=ADMIN_PATH_BYTES;}
        return frame_poll_packet(sockets[index],&packets[index][0],capacity,&filled[index]);
    }

    int take(int index,int data[ADMIN_PATH_BYTES],int size[1]){
        size[0]=frame_payload_size(&packets[index][0]);
        if(size[0]>0 && array_move(data,&packets[index][4],size[0])!=size[0]){return -1;}
        return this.release(index);
    }

    int release(int index){
        int handle;handle=sockets[index];
        sockets[index]=0;
        return handle;
    }

    void close(int index){
        if(sockets[index]>0){tcp_close(sockets[index]);}
        sockets[index]=0;
    }
};

#endif
