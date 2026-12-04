#ifndef __REMOTE_ADMIN_WORKSPACE_Y__
#define __REMOTE_ADMIN_WORKSPACE_Y__

#include "remote_admin_protocol.y"
#include <path.y>
#include <text_builder.y>

class AdminWorkspace{
    int share[1024];int share_length;
    int inbox[1024];int inbox_length;
    int sequence;

    int configure(){
        share_length=read_arg(3,share,1024);
        inbox_length=0;
        sequence=0;
        FileInfo info;info.init();
        if(share_length<1 || info.read_path(share,share_length)!=1 || info.kind()!=PATH_DIRECTORY){return -1;}
        return 0;
    }

    int configure_inbox(int argument){
        inbox_length=read_arg(argument,inbox,1024);
        FileInfo info;info.init();
        if(inbox_length<1 || info.read_path(inbox,inbox_length)!=1 || info.kind()!=PATH_DIRECTORY ||
           strcmp(share,inbox,1024)==0){return -1;}
        return 0;
    }

    int locate(int relative[769],int length,int target[1024],int directory){
        if(share_length<1 || admin_valid_relative(relative,length,directory)!=1 ||
           array_move(target,share,share_length)!=share_length){return -1;}
        int position;int start;int end;int next;
        position=share_length;start=0;
        target[position]=0;
        FileInfo info;info.init();
        if(info.read_path(target,position)!=1 || info.kind()!=PATH_DIRECTORY){return -1;}
        if(length==0){return position;}
        for(end=0;end<=length;end++){
            if(end==length || relative[end]==47){
                next=path_append_component(target,position,1024,&relative[start],end-start);
                if(next<1){return -1;}
                position=next;
                if(end<length || directory==1){
                    if(info.read_path(target,position)!=1 || info.kind()!=PATH_DIRECTORY){return -1;}
                }
                start=end+1;
            }
        }
        return position;
    }

    int inbox_capacity(){
        Directory directory;directory.init();
        if(directory.open(inbox,inbox_length)!=0){return ADMIN_UNAVAILABLE;}
        int name[1024];int kind[1];int length;int entries;
        entries=0;
        length=directory.read(name,1024,kind);
        while(length>0 && entries<ADMIN_INBOX_LIMIT){
            entries++;
            if(entries<ADMIN_INBOX_LIMIT){length=directory.read(name,1024,kind);}
        }
        if(directory.close()!=0 || length<0){return ADMIN_UNAVAILABLE;}
        if(entries>=ADMIN_INBOX_LIMIT){return ADMIN_FULL;}
        return ADMIN_OK;
    }

    int next_receipt(int name[256],int target[1024]){
        int prefix[16]="received-";int suffix[8]=".bin";int count;int length;int i;
        FileInfo info;info.init();
        for(i=0;i<ADMIN_INBOX_LIMIT;i++){
            sequence++;
            StringBuilder builder;builder.init();
            builder.append(prefix,9);
            builder.append_int(process_id());
            builder.append_char(45);
            builder.append_int(sequence);
            builder.append(suffix,4);
            count=builder.copy_to(name,256);
            if(count<1 || array_move(target,inbox,inbox_length)!=inbox_length){return -1;}
            length=path_append_component(target,inbox_length,1024,name,count);
            if(length<1){return -1;}
            if(info.read_path(target,length)==0){return length;}
        }
        return -1;
    }
};

#endif
