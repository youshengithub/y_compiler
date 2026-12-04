#ifndef __REMOTE_ADMIN_TRANSFER_Y__
#define __REMOTE_ADMIN_TRANSFER_Y__

#include "remote_admin_protocol.y"
#include <atomic_file.y>
#include <checksum.y>
#include <thread.y>

#define ADMIN_RECEIVE_SIZE 1
#define ADMIN_RECEIVE_BODY 2
#define ADMIN_RECEIVE_END 3
#define ADMIN_RECEIVE_CHECKSUM 4
#define ADMIN_RECEIVING -3
#define ADMIN_WAITING -4

class AdminTransfer{
    AdminSession session;
    int total;
    int expected_cell;
    int progress_cell;
    int cancellation_cell;
    AtomicFile target;
    ByteBuffer receive_data;
    Crc32 receive_checksum;
    int receive_path[1024];
    int receive_length;
    int receive_stage;
    int receive_expected;
    int receive_started;
    int receive_activity;

    void observe(int expected,int progress,int cancellation){
        expected_cell=expected;progress_cell=progress;cancellation_cell=cancellation;
    }

    int cancelled(){
        if(cancellation_cell<=0){return 0;}
        int flag[1];
        if(atomic_load(cancellation_cell,flag)!=0){return 1;}
        return flag[0];
    }

    void publish_total(){
        if(progress_cell>0){atomic_store(progress_cell,total);}
    }

    int send_file(int handle,int expected){
        total=0;
        if(expected<0 || expected>ADMIN_MAX_BYTES){return ADMIN_TOO_LARGE;}
        if(this.cancelled()!=0){return ADMIN_CANCELLED;}
        if(expected_cell>0){atomic_store(expected_cell,expected);}
        int metadata[1];metadata[0]=expected;
        if(session.send_values(metadata,1)!=1){return ADMIN_BAD_TRANSFER;}

        Crc32 checksum;checksum.init();
        ByteBuffer data;data.init();
        if(data.open(2048)!=0){return ADMIN_UNAVAILABLE;}
        defer data.close();
        int count;int expiry;
        expiry=monotonic_millis()+ADMIN_TRANSFER_TIMEOUT;
        while(total<expected){
            if(this.cancelled()!=0){return ADMIN_CANCELLED;}
            count=expected-total;
            if(count>2048){count=2048;}
            if(data.resize(0)!=0){return ADMIN_BAD_TRANSFER;}
            count=data.append_file(handle,count);
            if(count<=0 || monotonic_millis()>=expiry || checksum.update_buffer(data.handle,0,count)!=count ||
               session.wire.prepare_buffer(data.handle,0,count)!=0 || session.wire.flush_frame()!=1){
                return ADMIN_BAD_TRANSFER;
            }
            total+=count;
            this.publish_total();
        }
        if(this.cancelled()!=0){return ADMIN_CANCELLED;}
        if(file_read(handle,metadata,1)!=0 || session.send(metadata,0)!=1){return ADMIN_BAD_TRANSFER;}
        metadata[0]=checksum.digest();
        if(session.send_values(metadata,1)!=1){return ADMIN_BAD_TRANSFER;}
        return ADMIN_OK;
    }

    int begin_receive(int path[1024],int length){
        total=0;
        if(length<1 || length>=1024 || array_move(receive_path,path,length)!=length){return ADMIN_UNAVAILABLE;}
        receive_length=length;
        receive_path[length]=0;
        target.init();
        receive_data.init();
        receive_stage=ADMIN_RECEIVE_SIZE;
        receive_started=monotonic_millis();receive_activity=receive_started;
        return ADMIN_OK;
    }

    int receive_budget(int now){
        int idle;int remaining;
        idle=ADMIN_TIMEOUT-(now-receive_activity);
        remaining=ADMIN_TRANSFER_TIMEOUT-(now-receive_started);
        if(idle<remaining){return idle;}
        return remaining;
    }

    int receive_body(int milliseconds){
        if(receive_data.handle==0 && receive_data.open(2048)!=0){return ADMIN_UNAVAILABLE;}
        int capacity;capacity=receive_expected-total;
        if(capacity>2048){capacity=2048;}
        int end;end=0;
        if(milliseconds>0){end=monotonic_millis()+milliseconds;}
        int status;int count[1];
        status=session.wire.receive_buffer_until(receive_data.handle,capacity,count,end);
        if(status==FRAME_TIMEOUT){return ADMIN_WAITING;}
        if(status!=1 || count[0]<1 || receive_checksum.update_buffer(receive_data.handle,0,count[0])!=count[0] ||
           receive_data.write_file(target.staging.handle,0,count[0])!=count[0] || receive_data.resize(0)!=0){
            return ADMIN_BAD_TRANSFER;
        }
        receive_activity=monotonic_millis();
        total+=count[0];
        this.publish_total();
        if(total==receive_expected){receive_stage=ADMIN_RECEIVE_END;}
        return ADMIN_RECEIVING;
    }

    // Process one complete frame. A poll can pause during either its header or payload.
    int receive_next(int milliseconds){
        if(this.cancelled()!=0){return ADMIN_CANCELLED;}
        int remaining;remaining=this.receive_budget(monotonic_millis());
        if(remaining<=0 || milliseconds<0){return ADMIN_BAD_TRANSFER;}
        if(milliseconds>remaining){milliseconds=remaining;}
        if(receive_stage==ADMIN_RECEIVE_BODY){return this.receive_body(milliseconds);}
        int data[8];int count[1];int status;
        status=session.wire.receive_frame_for(data,8,count,milliseconds);
        if(status==FRAME_TIMEOUT){return ADMIN_WAITING;}
        if(status!=1){return ADMIN_BAD_TRANSFER;}
        receive_activity=monotonic_millis();
        if(receive_stage==ADMIN_RECEIVE_END){
            if(count[0]!=0){return ADMIN_BAD_TRANSFER;}
            receive_stage=ADMIN_RECEIVE_CHECKSUM;
            return ADMIN_RECEIVING;
        }
        int value[1];
        if(session.decode_values(data,count[0],value,1)!=0){return ADMIN_BAD_TRANSFER;}
        if(receive_stage==ADMIN_RECEIVE_CHECKSUM){
            if(value[0]!=receive_checksum.digest()){return ADMIN_BAD_TRANSFER;}
            return ADMIN_OK;
        }
        receive_expected=value[0];
        if(receive_expected<0 || receive_expected>ADMIN_MAX_BYTES){return ADMIN_TOO_LARGE;}
        if(expected_cell>0){atomic_store(expected_cell,receive_expected);}
        if(target.begin(receive_path,receive_length)!=0){return ADMIN_UNAVAILABLE;}
        receive_checksum.init();
        receive_stage=ADMIN_RECEIVE_BODY;
        if(receive_expected==0){receive_stage=ADMIN_RECEIVE_END;}
        return ADMIN_RECEIVING;
    }

    int finish_receive(int status){
        if(status==ADMIN_OK && this.cancelled()!=0){status=ADMIN_CANCELLED;}
        if(status==ADMIN_OK && target.commit()!=0){status=ADMIN_UNAVAILABLE;}
        target.abort();
        if(receive_data.handle>0){receive_data.close();}
        receive_stage=0;
        return status;
    }

    int receive_file(int path[1024],int length){
        int status;status=this.begin_receive(path,length);
        if(status!=ADMIN_OK){return status;}
        status=this.receive_next(ADMIN_TIMEOUT);
        while(status==ADMIN_RECEIVING || status==ADMIN_WAITING){status=this.receive_next(ADMIN_TIMEOUT);}
        return this.finish_receive(status);
    }
};

#endif
