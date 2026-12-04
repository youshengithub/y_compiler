#ifndef __REMOTE_ADMIN_DOWNLOAD_Y__
#define __REMOTE_ADMIN_DOWNLOAD_Y__

#include "remote_admin_protocol.y"
#include <checksum.y>

#define DOWNLOAD_STATUS 1
#define DOWNLOAD_SIZE 2
#define DOWNLOAD_BODY 3
#define DOWNLOAD_END 4
#define DOWNLOAD_CHECKSUM 5
#define ADMIN_DEFERRED -2

class AdminDownload{
    AdminSession session;
    File source;
    Crc32 checksum;
    ByteBuffer data;
    int stage;
    int response;
    int expected;
    int prepared;
    int sent;
    int result;
    int started;

    int begin(int socket,int path[1024],int length,int request_time){
        session.init();source.init();data.init();
        if(session.wire.adopt(socket)!=0){return -1;}
        if(session.wire.stream.set_nonblocking(1)!=0){session.close();return -1;}
        stage=DOWNLOAD_STATUS;
        started=request_time;sent=0;expected=0;
        response=ADMIN_UNAVAILABLE;
        if(source.open(path,length,FILE_READ_REGULAR)==0){
            expected=source.size();
            if(expected>=0 && expected<=ADMIN_MAX_BYTES){
                response=ADMIN_OK;
                checksum.init();
            }else{
                response=ADMIN_TOO_LARGE;
                source.close();
            }
        }
        return 0;
    }

    void end(int status){
        if(source.handle>0){source.close();}
        if(data.handle>0){data.close();}
        session.close();
        stage=0;result=status;
    }

    int budget(int now){
        return ADMIN_TRANSFER_TIMEOUT-(now-started);
    }

    int prepare(){
        int values[2];
        if(stage==DOWNLOAD_STATUS){
            values[0]=ADMIN_VERSION;values[1]=response;
            return session.wire.prepare_frame(values,2);
        }
        if(stage==DOWNLOAD_SIZE){values[0]=expected;return session.queue_values(values,1);}
        if(stage==DOWNLOAD_BODY){
            int count;
            count=expected-sent;
            if(count>2048){count=2048;}
            if(data.handle==0 && data.open(2048)!=0){return -1;}
            if(data.resize(0)!=0){return -1;}
            prepared=data.append_file(source.handle,count);
            if(prepared<=0 || checksum.update_buffer(data.handle,0,prepared)!=prepared){return -1;}
            return session.wire.prepare_buffer(data.handle,0,prepared);
        }
        if(stage==DOWNLOAD_END){
            if(source.read(values,1)!=0 || source.close()!=0){return -1;}
            return session.wire.prepare_frame(values,0);
        }
        values[0]=checksum.digest();
        return session.queue_values(values,1);
    }

    void advance(){
        if(stage==DOWNLOAD_STATUS && response!=ADMIN_OK){this.end(response);return;}
        if(stage==DOWNLOAD_SIZE && expected==0){stage=DOWNLOAD_END;return;}
        if(stage==DOWNLOAD_BODY){
            sent+=prepared;
            if(sent==expected){stage=DOWNLOAD_END;}
            return;
        }
        if(stage==DOWNLOAD_CHECKSUM){this.end(ADMIN_OK);return;}
        stage++;
    }

    // Advance a limited number of complete frames. A blocked write keeps the
    // partially sent frame queued until the next turn through the listener.
    void pump(){
        int frames;int wrote;
        for(frames=0;frames<ADMIN_TRANSFER_BURST && stage!=0;frames++){
            if(this.budget(monotonic_millis())<=0 ||
               (session.wire.queued==0 && this.prepare()!=0)){
                this.end(ADMIN_BAD_TRANSFER);return;
            }
            wrote=session.wire.flush_frame();
            if(wrote==FRAME_TIMEOUT){return;}
            if(wrote!=1){this.end(ADMIN_BAD_TRANSFER);return;}
            this.advance();
        }
    }
};

#endif
