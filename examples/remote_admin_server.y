#include "remote_admin_workspace.y"
#include "remote_admin_transfer.y"
#include "remote_admin_jobs.y"
#include "remote_admin_audit.y"
#include "remote_admin_notes.y"
#include "remote_admin_download.y"
#include "remote_admin_pending.y"
#include <file_checksum.y>
#include <math.y>
#include <stdio.y>

class AdminServer{
    TcpListener listener;
    AdminTransfer transfer;
    AdminWorkspace workspace;
    AdminChecksumJob job;
    AdminAudit history;
    AdminNotes notes;
    AdminDownload first_download;
    AdminDownload second_download;
    AdminTransfer incoming;
    AdminPendingRequests pending;
    int receipt[256];
    int token[32];
    int viewer_key[32];int viewer_enabled;int role;
    int file_path[1024];
    int image_path[1024];
    int file_length;
    int image_length;
    int started;
    int operation;
    int bytes;
    int job_entry;
    int request_started;

    int configure_share(){
        if(args_count()<4 || args_count()>7 || workspace.configure()!=0){return -1;}
        int next;next=4;
        int option[1024];int length;
        if(args_count()>next){
            length=read_arg(next,option,1024);
            if(length<1){return -1;}
            if(length<2 || option[0]!=45 || option[1]!=45){
                if(workspace.configure_inbox(next)!=0){return -1;}
                next++;
            }
        }
        if(args_count()==next){return 0;}
        int viewer_option[16]="--viewer-key";
        if(args_count()!=next+2 || read_arg(next,option,1024)!=12 || strcmp(option,viewer_option,16)!=0 ||
           admin_load_token(next+1,viewer_key)!=0){return -1;}
        int delta;int i;delta=0;
        for(i=0;i<ADMIN_TOKEN_SIZE;i++){delta=delta|(token[i]^viewer_key[i]);}
        if(delta==0){return -1;}
        viewer_enabled=1;
        return 0;
    }

    int configure(){
        listener.init();
        viewer_enabled=0;
        if(admin_load_token(1,token)!=0){return -1;}
        file_length=read_arg(2,file_path,1024);
        int share_flag[8]="--share";
        if(file_length==7 && strcmp(file_path,share_flag,8)==0){
            file_length=0;image_length=0;
            return this.configure_share();
        }
        if(args_count()!=4){return -1;}
        image_length=read_arg(3,image_path,1024);
        if(file_length<=0 || image_length<=0){return -1;}
        return 0;
    }

    int reply(int status){
        if(transfer.session.send_status(status)!=1){return -1;}
        return status;
    }

    int send_number(int value){
        if(value<0){return this.reply(ADMIN_UNAVAILABLE);}
        int text[21];int length;
        length=int_to_str_checked(value,text,21);
        if(length<1 || this.reply(ADMIN_OK)!=ADMIN_OK || transfer.session.send(text,length)!=1){return -1;}
        return ADMIN_OK;
    }

    int send_legacy_file(int path[1024],int length){
        if(length<1){return this.reply(ADMIN_DISABLED);}
        File input;input.init();
        if(input.open(path,length,FILE_READ_REGULAR)!=0){
            return this.reply(ADMIN_UNAVAILABLE);
        }
        int expected;expected=input.size();
        if(expected<0 || expected>ADMIN_MAX_BYTES){
            input.close();
            return this.reply(ADMIN_UNAVAILABLE);
        }
        int data[4096];int count;int total;int status;
        count=0;
        total=0;
        status=transfer.session.send_status(ADMIN_OK);
        while(status==1){
            count=input.read(data,4096);
            if(count<=0){break;}
            total+=count;
            if(total>expected){status=-1;break;}
            status=transfer.session.send(data,count);
        }
        bytes=total;
        if(input.close()!=0 || status!=1 || count<0 || total!=expected){return -1;}
        if(transfer.session.send(data,0)!=1){return -1;}
        return ADMIN_OK;
    }

    int checksum(int path[1024],int length){
        if(length<1){return this.reply(ADMIN_DISABLED);}
        File input;input.init();
        if(input.open(path,length,FILE_READ_REGULAR)!=0){return this.reply(ADMIN_UNAVAILABLE);}
        int length_bytes;length_bytes=input.size();
        if(length_bytes<0 || length_bytes>ADMIN_MAX_BYTES){
            input.close();return this.reply(ADMIN_TOO_LARGE);
        }
        int digest;digest=crc32_read(input.handle,ADMIN_MAX_BYTES);
        if(input.close()!=0 || digest<0){return this.reply(ADMIN_UNAVAILABLE);}
        bytes=length_bytes;
        return this.send_number(digest);
    }

    int health(){
        int data[6];
        data[0]=process_id();data[1]=host_platform();data[2]=monotonic_millis()-started;
        data[3]=0;data[4]=0;
        if(workspace.share_length>0){data[3]=1;}
        if(role==ADMIN_ROLE_OPERATOR && workspace.inbox_length>0){data[4]=1;}
        data[5]=ADMIN_MAX_BYTES;
        if(this.reply(ADMIN_OK)!=ADMIN_OK || transfer.session.send_values(data,6)!=1){return -1;}
        return ADMIN_OK;
    }

    int list_files(int directory_path[1024],int length,int tree){
        Directory directory;directory.init();
        if(directory.open(directory_path,length)!=0){return this.reply(ADMIN_UNAVAILABLE);}
        int status;status=this.reply(ADMIN_OK);
        int name[1024];int size;int kind[1];int entries;int scanned;
        entries=0;scanned=0;size=0;
        while(status==ADMIN_OK){
            size=directory.read(name,1024,kind);
            if(size<=0){break;}
            scanned++;
            if(scanned>4096){status=ADMIN_TRUNCATED;break;}
            if((kind[0]==PATH_FILE || (tree==1 && kind[0]==PATH_DIRECTORY)) && admin_valid_name(name,size)==1){
                if(entries==ADMIN_LIST_LIMIT){status=ADMIN_TRUNCATED;break;}
                int written;
                if(tree==1){written=transfer.session.send_entry(name,size,kind[0]);}
                else{written=transfer.session.send_name(name,size);}
                if(written!=1){status=0-1;break;}
                entries++;
            }
        }
        if(directory.close()!=0 || size<0 || status<0){return -1;}
        int end[1];end[0]=0;
        int end_length;end_length=0;
        if(status==ADMIN_TRUNCATED){end_length=1;}
        if(transfer.session.send(end,end_length)!=1){return -1;}
        return status;
    }

    int diagnostics(){
        int data[6];
        data[0]=history.requests;data[1]=history.succeeded;data[2]=history.requests-history.succeeded;
        data[3]=history.sent;data[4]=history.received;data[5]=monotonic_millis()-started;
        if(this.reply(ADMIN_OK)!=ADMIN_OK || transfer.session.send_values(data,6)!=1){return -1;}
        return ADMIN_OK;
    }

    int audit_history(){
        int data[5];int count;int i;
        count=history.count;data[0]=count;
        if(this.reply(ADMIN_OK)!=ADMIN_OK || transfer.session.send_values(data,1)!=1){return -1;}
        for(i=0;i<count;i++){
            if(history.read(i,data)!=0 || transfer.session.send_values(data,5)!=1){return -1;}
        }
        return ADMIN_OK;
    }

    int notes_history(){
        int data[2];int message[241];int count;int length;int i;
        count=notes.count;data[0]=count;
        if(this.reply(ADMIN_OK)!=ADMIN_OK || transfer.session.send_values(data,1)!=1){return -1;}
        for(i=0;i<count;i++){
            length=notes.read(i,data,message);
            if(length<1 || transfer.session.send_values(data,2)!=1 ||
               transfer.session.send_text(message,length,0)!=1){return -1;}
        }
        return ADMIN_OK;
    }

    int post_note(int data[ADMIN_TEXT_BYTES],int count){
        int message[241];int length;int receipt[2];
        length=transfer.session.decode_text(data,count,message,0);
        if(length<1 || notes.append(message,length,receipt)!=0){return this.reply(ADMIN_BAD_REQUEST);}
        if(this.reply(ADMIN_OK)!=ADMIN_OK || transfer.session.send_values(receipt,2)!=1){return -1;}
        return ADMIN_OK;
    }

    int text_preview(int path[1024],int length){
        File input;input.init();
        if(input.open(path,length,FILE_READ_REGULAR)!=0){return this.reply(ADMIN_UNAVAILABLE);}
        int text[241];int count;int point;int scanned;int truncated[1];
        count=0;scanned=0;point=0;truncated[0]=0;
        while(count<ADMIN_TEXT_LIMIT && scanned<ADMIN_TEXT_LIMIT*2){
            point=input.read_char();
            if(point<0){break;}
            scanned++;
            if(point!=13){
                if(admin_safe_text_point(point,1)!=1){point=0-2;break;}
                text[count]=point;count++;
            }
        }
        if(point>=0 && input.read_char()!= -1){truncated[0]=1;}
        if(input.close()!=0 || point< -1){return this.reply(ADMIN_UNAVAILABLE);}
        if(this.reply(ADMIN_OK)!=ADMIN_OK || transfer.session.send_values(truncated,1)!=1 ||
           transfer.session.send_text(text,count,1)!=1){return -1;}
        return ADMIN_OK;
    }

    int file_info(int path[1024],int length){
        FileInfo info;info.init();
        if(info.read_path(path,length)!=1 || info.kind()!=PATH_FILE){return this.reply(ADMIN_UNAVAILABLE);}
        int data[2];data[0]=info.size();data[1]=info.modified_millis();
        if(this.reply(ADMIN_OK)!=ADMIN_OK || transfer.session.send_values(data,2)!=1){return -1;}
        return ADMIN_OK;
    }

    int download(int path[1024],int length){
        if(first_download.stage!=0 && second_download.stage!=0){return this.reply(ADMIN_BUSY);}
        int socket;socket=transfer.session.wire.release();
        if(socket<=0){return -1;}
        int status;
        if(first_download.stage==0){status=first_download.begin(socket,path,length,request_started);}
        else{status=second_download.begin(socket,path,length,request_started);}
        if(status!=0){return -1;}
        return ADMIN_DEFERRED;
    }

    void pump_download(ref AdminDownload current,int ready,int now){
        if(current.stage==0 || (ready==0 && current.budget(now)>0)){return;}
        current.pump();
        if(current.stage==0){
            this.audit_event(ADMIN_GET,current.result,current.sent,monotonic_millis()-current.started);
        }
    }

    void pump_downloads(int events[4],int now){
        this.pump_download(&first_download,events[2],now);
        this.pump_download(&second_download,events[3],now);
    }

    int act_on_file(int action,int data[ADMIN_PATH_BYTES],int count){
        int relative[769];int size;int path[1024];int length;int directory;
        directory=0;
        if(action==ADMIN_TREE){directory=1;}
        size=transfer.session.decode_path(data,count,relative,directory);
        if(size<0){return this.reply(ADMIN_BAD_NAME);}
        length=workspace.locate(relative,size,path,directory);
        if(length<1){return this.reply(ADMIN_UNAVAILABLE);}
        if(action==ADMIN_TREE){return this.list_files(path,length,1);}
        if(action==ADMIN_INFO){return this.file_info(path,length);}
        if(action==ADMIN_TEXT_PREVIEW){return this.text_preview(path,length);}
        if(action==ADMIN_CHECK){return this.checksum(path,length);}
        if(action==ADMIN_JOB_START){
            int status;status=job.start(path,length,job_entry);
            if(status!=ADMIN_OK){return this.reply(status);}
            return this.job_report(ADMIN_JOB_STATUS);
        }
        return this.download(path,length);
    }

    int job_report(int action){
        if(workspace.share_length<1){return this.reply(ADMIN_DISABLED);}
        if(action==ADMIN_JOB_CANCEL){job.cancel();}
        int values[5];
        if(job.report(values)!=0){return this.reply(ADMIN_UNAVAILABLE);}
        if(this.reply(ADMIN_OK)!=ADMIN_OK || transfer.session.send_values(values,5)!=1){return -1;}
        return ADMIN_OK;
    }

    int upload(){
        if(workspace.inbox_length<1){return this.reply(ADMIN_DISABLED);}
        if(incoming.receive_stage!=0){return this.reply(ADMIN_BUSY);}
        int status;status=workspace.inbox_capacity();
        if(status!=ADMIN_OK){return this.reply(status);}
        int path[1024];int length;
        length=workspace.next_receipt(receipt,path);
        if(length<1){return this.reply(ADMIN_UNAVAILABLE);}
        status=incoming.begin_receive(path,length);
        if(status!=ADMIN_OK){return this.reply(status);}
        if(this.reply(ADMIN_OK)!=ADMIN_OK){incoming.finish_receive(ADMIN_CANCELLED);return -1;}
        int socket;socket=transfer.session.wire.release();
        incoming.session.init();
        if(incoming.session.adopt(socket)!=0){
            incoming.finish_receive(ADMIN_CANCELLED);incoming.session.close();return -1;
        }
        return ADMIN_DEFERRED;
    }

    void pump_upload(){
        if(incoming.receive_stage==0){return;}
        int frames;int status;
        for(frames=0;frames<ADMIN_TRANSFER_BURST;frames++){
            status=incoming.receive_next(0);
            if(status==ADMIN_WAITING){return;}
            if(status!=ADMIN_RECEIVING){
                status=incoming.finish_receive(status);
                this.audit_event(ADMIN_PUT,status,incoming.total,monotonic_millis()-incoming.receive_started);
                if(incoming.session.send_status(status)==1 && status==ADMIN_OK){
                    incoming.session.send_name(receipt,strlen(receipt,256));
                }
                incoming.session.close();
                return;
            }
        }
    }

    int authorize(int data[34],int size){
        if(size!=ADMIN_REQUEST_SIZE || data[0]!=ADMIN_VERSION){
            return ADMIN_BAD_REQUEST;
        }
        int difference;int viewer_difference;int i;
        difference=0;viewer_difference=0;
        for(i=0;i<ADMIN_TOKEN_SIZE;i++){
            difference=difference|(data[i+2]^token[i]);
            viewer_difference=viewer_difference|(data[i+2]^viewer_key[i]);
        }
        role=0;
        if(difference==0){role=ADMIN_ROLE_OPERATOR;}
        else if(viewer_enabled==1 && viewer_difference==0){role=ADMIN_ROLE_VIEWER;}
        if(role==0){return ADMIN_UNAUTHORIZED;}
        operation=data[1];
        if(role==ADMIN_ROLE_VIEWER && admin_viewer_action(operation)!=1){return ADMIN_FORBIDDEN;}
        return ADMIN_OK;
    }

    int serve_request(int index){
        if(operation==ADMIN_NOTE_POST || admin_named_action(operation)!=0){
            if(operation!=ADMIN_NOTE_POST && workspace.share_length<1){return this.reply(ADMIN_DISABLED);}
            if(this.reply(ADMIN_OK)!=ADMIN_OK){return -1;}
            int handle;handle=transfer.session.wire.release();
            if(handle<=0){return -1;}
            pending.await_frame(index,handle,operation,role,monotonic_millis());
            return ADMIN_DEFERRED;
        }
        if(operation==ADMIN_STATUS){return this.send_number(process_id());}
        if(operation==ADMIN_FILE){return this.send_legacy_file(file_path,file_length);}
        if(operation==ADMIN_IMAGE){return this.send_legacy_file(image_path,image_length);}
        if(operation==ADMIN_CRC32){return this.checksum(file_path,file_length);}
        if(operation==ADMIN_HEALTH){return this.health();}
        if(operation==ADMIN_LIST){
            if(workspace.share_length<1){return this.reply(ADMIN_DISABLED);}
            int root[1];int directory_path[1024];int length;
            length=workspace.locate(root,0,directory_path,1);
            if(length<1){return this.reply(ADMIN_UNAVAILABLE);}
            return this.list_files(directory_path,length,0);
        }
        if(operation==ADMIN_PUT){return this.upload();}
        if(operation==ADMIN_DIAGNOSTICS){return this.diagnostics();}
        if(operation==ADMIN_AUDIT){return this.audit_history();}
        if(operation==ADMIN_NOTE_LIST){return this.notes_history();}
        if(operation==ADMIN_JOB_STATUS || operation==ADMIN_JOB_CANCEL){return this.job_report(operation);}
        return this.reply(ADMIN_BAD_REQUEST);
    }

    void audit_event(int action,int status,int count,int elapsed){
        int op[16]="audit op=";int result[12]=" status=";
        int volume[12]=" bytes=";int duration[16]=" elapsed_ms=";int date[16]=" time_ms=";
        history.add(action,status,count,elapsed);
        print_str(op,16);print_int(action);
        print_str(result,12);print_int(status);
        print_str(volume,12);print_int(count);
        print_str(duration,16);print_int(elapsed);
        print_str(date,16);println_int(unix_millis());
        flush_stdout();
    }

    int wait_for_activity(int events[ADMIN_PENDING_EVENTS]){
        int handles[ADMIN_PENDING_EVENTS];int interests[ADMIN_PENDING_EVENTS];
        handles[0]=listener.handle;
        interests[0]=NET_READ;interests[1]=0;interests[2]=0;interests[3]=0;
        int timeout;int now;
        timeout=2147483647;now=monotonic_millis();
        if(incoming.receive_stage!=0){
            handles[1]=incoming.session.wire.stream.handle;interests[1]=NET_READ;
            timeout=min(timeout,incoming.receive_budget(now));
        }
        if(first_download.stage!=0){
            handles[2]=first_download.session.wire.stream.handle;interests[2]=NET_WRITE;
            timeout=min(timeout,first_download.budget(now));
        }
        if(second_download.stage!=0){
            handles[3]=second_download.session.wire.stream.handle;interests[3]=NET_WRITE;
            timeout=min(timeout,second_download.budget(now));
        }
        if(pending.available()<0){interests[0]=0;}
        int index;int slot;
        for(index=0;index<ADMIN_PENDING_LIMIT;index++){
            slot=ADMIN_PENDING_OFFSET+index;
            interests[slot]=0;
            if(pending.sockets[index]>0){
                handles[slot]=pending.sockets[index];interests[slot]=NET_READ;
                timeout=min(timeout,pending.budget(index,now));
            }
        }
        return net_wait(handles,interests,events,ADMIN_PENDING_EVENTS,max(timeout,0));
    }

    int attach_request(int index,int handle){
        transfer.session.init();
        operation=pending.actions[index];role=pending.roles[index];
        bytes=0;request_started=pending.started[index];
        return transfer.session.adopt(handle);
    }

    void end_request(int status){
        if(status!=ADMIN_DEFERRED){
            transfer.session.close();
            this.audit_event(operation,status,bytes,monotonic_millis()-request_started);
        }
    }

    void drop_pending(int index){
        if(pending.actions[index]==0){
            pending.close(index);
            this.audit_event(0,-1,0,monotonic_millis()-pending.started[index]);
            return;
        }
        int handle;int status;
        handle=pending.release(index);status=-1;
        if(this.attach_request(index,handle)==0){
            if(operation==ADMIN_NOTE_POST){status=this.reply(ADMIN_BAD_REQUEST);}
            else{status=this.reply(ADMIN_BAD_NAME);}
        }
        this.end_request(status);
    }

    void process_pending(int index,int readable,int now){
        if(pending.sockets[index]<=0){return;}
        if(pending.budget(index,now)<=0){this.drop_pending(index);return;}
        if(readable==0){return;}
        int status;status=pending.poll(index);
        if(status==FRAME_TIMEOUT){return;}
        if(status!=1){this.drop_pending(index);return;}
        int handle;int data[ADMIN_PATH_BYTES];int size[1];
        handle=pending.take(index,data,size);
        if(handle<=0){pending.close(index);return;}
        status=-1;
        if(this.attach_request(index,handle)==0){
            if(operation==0){
                status=this.authorize(data,size[0]);
                if(status==ADMIN_OK){status=this.serve_request(index);}
                else{status=this.reply(status);}
            }else if(operation==ADMIN_NOTE_POST){
                status=this.post_note(data,size[0]);
            }else{
                status=this.act_on_file(operation,data,size[0]);
            }
        }
        this.end_request(status);
    }

    int run(int port,int entry){
        int local[10]="127.0.0.1";
        if(listener.listen(local,9,port)!=0){return -1;}
        int bound;bound=listener.local_port();
        if(bound<=0 || listener.set_accept_timeout(1)!=0){listener.close();return -1;}
        job_entry=entry;
        if(workspace.share_length>0 && job.init()!=0){listener.close();return -1;}
        started=monotonic_millis();
        int ready[16]="Listening on ";
        print_str(ready,16);
        println_int(bound);
        flush_stdout();

        int events[ADMIN_PENDING_EVENTS];int accepted;int index;int slot;int now;
        while(1){
            if(this.wait_for_activity(events)<0){break;}
            now=monotonic_millis();
            if(incoming.receive_stage!=0 && (events[1]!=0 || incoming.receive_budget(now)<=0)){
                this.pump_upload();
            }
            this.pump_downloads(events,now);
            for(index=0;index<ADMIN_PENDING_LIMIT;index++){
                this.process_pending(index,events[ADMIN_PENDING_OFFSET+index],now);
            }
            if(events[0]==0){continue;}
            slot=pending.available();
            if(slot<0){continue;}
            accepted=listener.accept();
            if(accepted<=0 && accepted!= -2){break;}
            if(accepted>0){
                pending.begin(slot,accepted,monotonic_millis());
            }
        }
        for(index=0;index<ADMIN_PENDING_LIMIT;index++){pending.close(index);}
        if(first_download.stage!=0){first_download.end(ADMIN_CANCELLED);}
        if(second_download.stage!=0){second_download.end(ADMIN_CANCELLED);}
        if(incoming.receive_stage!=0){incoming.finish_receive(ADMIN_CANCELLED);incoming.session.close();}
        if(workspace.share_length>0){job.close();}
        listener.close();
        return -1;
    }
};

int port;port=admin_port(0);
AdminServer server;
int admin_job_worker(int argument){return server.job.execute();}
if(port<0 || server.configure()!=0){
    int usage[144]="usage: server PORT TOKEN_FILE --share DIRECTORY [INBOX] [--viewer-key TOKEN_FILE] | PORT TOKEN_FILE SHARED_FILE IMAGE_FILE";
    print_error(usage,144);print_error_char(10);
    exit_process(2);
}
if(server.run(port,&admin_job_worker)!=0){
    int failed[32]="listener stopped";
    print_error(failed,32);print_error_char(10);
    exit_process(1);
}
