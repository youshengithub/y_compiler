#include "remote_admin_client_core.y"
#include "remote_admin_profiles.y"
#include <stdio.y>

int admin_action(int argument){
    int text[16];int status[8]="status";int file[8]="file";
    int image[8]="image";int checksum[8]="crc32";
    int list[8]="list";int info[8]="info";int get[8]="get";
    int put[8]="put";int health[8]="health";int check[8]="check";
    int job_start[16]="job-start";int job_status[16]="job-status";int job_cancel[16]="job-cancel";
    int tree[8]="tree";int diagnostics[16]="diagnostics";int audit[8]="audit";
    int note[8]="note";int notes[8]="notes";int preview[8]="preview";
    if(read_arg(argument,text,16)<1){return 0;}
    if(strcmp(text,status,8)==0){return ADMIN_STATUS;}
    if(strcmp(text,file,8)==0){return ADMIN_FILE;}
    if(strcmp(text,image,8)==0){return ADMIN_IMAGE;}
    if(strcmp(text,checksum,8)==0){return ADMIN_CRC32;}
    if(strcmp(text,list,8)==0){return ADMIN_LIST;}
    if(strcmp(text,info,8)==0){return ADMIN_INFO;}
    if(strcmp(text,get,8)==0){return ADMIN_GET;}
    if(strcmp(text,put,8)==0){return ADMIN_PUT;}
    if(strcmp(text,health,8)==0){return ADMIN_HEALTH;}
    if(strcmp(text,check,8)==0){return ADMIN_CHECK;}
    if(strcmp(text,job_start,16)==0){return ADMIN_JOB_START;}
    if(strcmp(text,job_status,16)==0){return ADMIN_JOB_STATUS;}
    if(strcmp(text,job_cancel,16)==0){return ADMIN_JOB_CANCEL;}
    if(strcmp(text,tree,8)==0){return ADMIN_TREE;}
    if(strcmp(text,diagnostics,16)==0){return ADMIN_DIAGNOSTICS;}
    if(strcmp(text,audit,8)==0){return ADMIN_AUDIT;}
    if(strcmp(text,note,8)==0){return ADMIN_NOTE_POST;}
    if(strcmp(text,notes,8)==0){return ADMIN_NOTE_LIST;}
    if(strcmp(text,preview,8)==0){return ADMIN_TEXT_PREVIEW;}
    return 0;
}

void admin_json_number(int key[20],int value){
    out(34);print_str(key,20);out(34);out(58);print_int(value);
}

class AdminCommand{
    AdminClient client;
    int port;int action;
    int path[1024];int path_length;
    int name[769];int name_length;
    int message[241];int message_length;

    int connection(){
        int option[16];int profiles[16]="--profile";
        if(read_arg(0,option,16)==9 && strcmp(option,profiles,16)==0){
            int file[1024];int file_length;int label[81];int length;
            int endpoint[1];int key[1024];int size[1];
            file_length=read_arg(1,file,1024);length=read_arg(2,label,81);
            if(admin_find_profile(file,file_length,label,length,endpoint,key,size)!=0 ||
               admin_load_token_file(key,size[0],client.token)!=0){return -1;}
            port=endpoint[0];
            return 3;
        }
        port=admin_port(0);
        if(port<=0 || admin_load_token(1,client.token)!=0){return -1;}
        return 2;
    }

    int configure(){
        int command;command=this.connection();
        if(command<0){return -1;}
        action=admin_action(command);
        if(action==0){return -1;}
        int expected;expected=command+1;
        if(action==ADMIN_TREE){
            name_length=0;
            if(args_count()>expected){
                name_length=read_arg(expected,name,769);
                if(admin_valid_relative(name,name_length,1)!=1){return -1;}
                expected++;
            }
        }else if(admin_named_action(action)==1){
            name_length=read_arg(expected,name,769);
            if(admin_valid_relative(name,name_length,0)!=1){return -1;}
            expected++;
        }
        if(action==ADMIN_FILE || action==ADMIN_IMAGE || action==ADMIN_GET || action==ADMIN_PUT){
            path_length=read_arg(expected,path,1024);
            if(path_length<1){return -1;}
            expected++;
        }
        if(action==ADMIN_NOTE_POST){
            message_length=read_arg(expected,message,241);
            if(message_length<1 || admin_safe_text(message,message_length,0)!=1){return -1;}
            expected++;
        }
        if(args_count()!=expected){return -1;}
        return 0;
    }

    int list_files(){
        int item[256];int kind[1];int length;
        length=1;
        while(length>0){
            if(action==ADMIN_TREE){length=client.transfer.session.read_entry(item,kind);}
            else{length=client.transfer.session.read_name(item);}
            if(length<=0){break;}
            if(action==ADMIN_TREE){
                if(kind[0]==PATH_DIRECTORY){out(68);}
                else{out(70);}
                out(9);
            }
            print_str(item,length);println();
        }
        if(length==0){return ADMIN_OK;}
        if(length== -2){return ADMIN_TRUNCATED;}
        return ADMIN_BAD_TRANSFER;
    }

    int diagnostics(){
        int data[6];
        if(client.transfer.session.read_values(data,6)!=0){return ADMIN_BAD_TRANSFER;}
        int requests[20]="requests";int success[20]="succeeded";int failure[20]="failed";
        int sent[20]="downloaded_bytes";int received[20]="uploaded_bytes";int uptime[20]="uptime_ms";
        out(123);admin_json_number(requests,data[0]);out(44);admin_json_number(success,data[1]);out(44);
        admin_json_number(failure,data[2]);out(44);admin_json_number(sent,data[3]);out(44);
        admin_json_number(received,data[4]);out(44);admin_json_number(uptime,data[5]);out(125);println();
        return ADMIN_OK;
    }

    int audit(){
        int data[5];int count;int i;
        if(client.transfer.session.read_values(data,1)!=0 || data[0]<0 || data[0]>32){return ADMIN_BAD_TRANSFER;}
        count=data[0];
        int timestamp[20]="time_ms";int operation[20]="operation";int result[20]="status";
        int bytes[20]="bytes";int elapsed[20]="elapsed_ms";
        for(i=0;i<count;i++){
            if(client.transfer.session.read_values(data,5)!=0){return ADMIN_BAD_TRANSFER;}
            out(123);admin_json_number(timestamp,data[0]);out(44);admin_json_number(operation,data[1]);out(44);
            admin_json_number(result,data[2]);out(44);admin_json_number(bytes,data[3]);out(44);
            admin_json_number(elapsed,data[4]);out(125);println();
        }
        return ADMIN_OK;
    }

    int notes(){
        int data[2];int count;int i;int text[241];int length;
        if(client.transfer.session.read_values(data,1)!=0 || data[0]<0 || data[0]>ADMIN_NOTES_LIMIT){return ADMIN_BAD_TRANSFER;}
        count=data[0];
        for(i=0;i<count;i++){
            if(client.transfer.session.read_values(data,2)!=0){return ADMIN_BAD_TRANSFER;}
            length=client.transfer.session.read_text(text,0);
            if(length<1){return ADMIN_BAD_TRANSFER;}
            print_int(data[0]);out(9);print_int(data[1]);out(9);print_str(text,length);println();
        }
        return ADMIN_OK;
    }

    int preview(){
        int flag[1];int text[241];int length;
        if(client.transfer.session.read_values(flag,1)!=0 || (flag[0]!=0 && flag[0]!=1)){return ADMIN_BAD_TRANSFER;}
        length=client.transfer.session.read_text(text,1);
        if(length<0){return ADMIN_BAD_TRANSFER;}
        print_str(text,length);
        if(flag[0]==1){return ADMIN_PREVIEW_LIMIT;}
        return ADMIN_OK;
    }

    int print_values(){
        int data[6];
        if(action==ADMIN_JOB_START || action==ADMIN_JOB_STATUS || action==ADMIN_JOB_CANCEL){
            if(client.transfer.session.read_values(data,5)!=0){return ADMIN_BAD_TRANSFER;}
            int id[20]="id";int state[20]="state";int bytes[20]="bytes";
            int total[20]="total";int crc[20]="crc32";
            out(123);admin_json_number(id,data[0]);out(44);admin_json_number(state,data[1]);out(44);
            admin_json_number(bytes,data[2]);out(44);admin_json_number(total,data[3]);out(44);
            admin_json_number(crc,data[4]);out(125);println();
            return ADMIN_OK;
        }
        if(action==ADMIN_INFO){
            if(client.transfer.session.read_values(data,2)!=0 || data[0]<0){return ADMIN_BAD_TRANSFER;}
            int size[20]="size";int date[20]="modified_ms";
            out(123);admin_json_number(size,data[0]);out(44);
            admin_json_number(date,data[1]);out(125);println();
            return ADMIN_OK;
        }
        if(client.transfer.session.read_values(data,6)!=0){return ADMIN_BAD_TRANSFER;}
        int pid[20]="pid";int platform[20]="platform";int uptime[20]="uptime_ms";
        int share[20]="share";int inbox[20]="uploads";int maximum[20]="max_bytes";
        out(123);admin_json_number(pid,data[0]);out(44);admin_json_number(platform,data[1]);out(44);
        admin_json_number(uptime,data[2]);out(44);admin_json_number(share,data[3]);out(44);
        admin_json_number(inbox,data[4]);out(44);admin_json_number(maximum,data[5]);out(125);println();
        return ADMIN_OK;
    }

    int run(){
        int status;
        if(action==ADMIN_NOTE_POST){
            int receipt[2];status=client.post_note(port,message,message_length,receipt);
            if(status==ADMIN_OK){println_int(receipt[0]);}
            return status;
        }
        if(action==ADMIN_PUT){
            int receipt[256];status=client.upload(port,path,path_length,receipt);
            if(status==ADMIN_OK){print_str(receipt,256);println();}
            return status;
        }
        status=client.begin(port,action,name,name_length);
        if(status!=ADMIN_OK){return status;}
        if(action==ADMIN_FILE || action==ADMIN_IMAGE){return client.save_file(path,path_length);}
        if(action==ADMIN_GET){return client.transfer.receive_file(path,path_length);}
        if(action==ADMIN_LIST || action==ADMIN_TREE){return this.list_files();}
        if(action==ADMIN_DIAGNOSTICS){return this.diagnostics();}
        if(action==ADMIN_AUDIT){return this.audit();}
        if(action==ADMIN_NOTE_LIST){return this.notes();}
        if(action==ADMIN_TEXT_PREVIEW){return this.preview();}
        if(action==ADMIN_HEALTH || action==ADMIN_INFO || action==ADMIN_JOB_START ||
           action==ADMIN_JOB_STATUS || action==ADMIN_JOB_CANCEL){return this.print_values();}
        int result[1];status=client.read_number(action,result);
        if(status==ADMIN_OK){println_int(result[0]);}
        return status;
    }
};

void admin_usage(int stream){
    int header[80]="usage: client PORT TOKEN_FILE COMMAND [ARGUMENTS]";
    int profile[80]="       client --profile FILE NAME COMMAND [ARGUMENTS]";
    int browse[96]="  health | diagnostics | audit | list | tree [DIR]";
    int files[96]="  info PATH | check PATH | preview PATH | get PATH OUTPUT | put INPUT";
    int jobs[96]="  job-start PATH | job-status | job-cancel";
    int notes[64]="  note TEXT | notes";
    int legacy[96]="  status | crc32 | file OUTPUT | image OUTPUT";
    int newline[1];newline[0]=10;
    write_text_stream(header,80,stream);write_text_stream(newline,1,stream);
    write_text_stream(profile,80,stream);write_text_stream(newline,1,stream);
    write_text_stream(browse,96,stream);write_text_stream(newline,1,stream);
    write_text_stream(files,96,stream);write_text_stream(newline,1,stream);
    write_text_stream(jobs,96,stream);write_text_stream(newline,1,stream);
    write_text_stream(notes,64,stream);write_text_stream(newline,1,stream);
    write_text_stream(legacy,96,stream);write_text_stream(newline,1,stream);
}

int option[8];int help[8]="--help";
if(args_count()==1 && read_arg(0,option,8)==6 && strcmp(option,help,8)==0){
    admin_usage(STREAM_STDOUT);exit_process(0);
}
AdminCommand command;
if(command.configure()!=0){
    admin_usage(STREAM_STDERR);exit_process(2);
}
int status;status=command.run();
command.client.close();
if(status!=ADMIN_OK){
    int error[96];admin_error_text(status,error);
    print_error(error,96);print_error_char(10);
    if(status==ADMIN_TRUNCATED || status==ADMIN_PREVIEW_LIMIT){exit_process(3);}
    exit_process(1);
}
