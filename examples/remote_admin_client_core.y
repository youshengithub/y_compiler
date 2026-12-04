#ifndef __REMOTE_ADMIN_CLIENT_CORE_Y__
#define __REMOTE_ADMIN_CLIENT_CORE_Y__

#include "remote_admin_transfer.y"

class AdminClient{
    AdminTransfer transfer;
    AtomicFile output;
    int token[32];

    int read_number(int action,int result[1]){
        int text[21];int size[1];int parsed[1];int i;
        if(transfer.session.receive(text,21,size)!=1 || size[0]<1){return -1;}
        for(i=0;i<size[0];i++){if(is_digit(text[i])!=1){return -1;}}
        if(parse_int(text,size[0],parsed)!=1){return -1;}
        if(action==ADMIN_STATUS && parsed[0]<=0){return -1;}
        if((action==ADMIN_CRC32 || action==ADMIN_CHECK) && parsed[0]>4294967295){return -1;}
        result[0]=parsed[0];
        return 0;
    }

    int save_file(int path[1024],int length){
        if(output.begin(path,length)!=0){return -1;}
        int data[4096];int size[1];int total;int state;
        total=0;
        state=transfer.session.receive(data,4096,size);
        while(state==1 && size[0]>0){
            total+=size[0];
            if(total>ADMIN_MAX_BYTES || output.write(data,size[0])!=size[0]){return -1;}
            state=transfer.session.receive(data,4096,size);
        }
        if(state!=1){return -1;}
        return output.commit();
    }

    int begin(int port,int action,int name[769],int length){
        transfer.session.init();output.init();
        if(transfer.session.dial(port)!=0 || transfer.session.request(action,token)!=1){return -1;}
        if(action==ADMIN_CRC32){return transfer.session.read_status_for(ADMIN_TRANSFER_TIMEOUT);}
        int status;status=transfer.session.read_status();
        if(status!=ADMIN_OK || admin_named_action(action)==0){return status;}
        int root;root=0;
        if(action==ADMIN_TREE){root=1;}
        if(transfer.session.send_path(name,length,root)!=1){return ADMIN_BAD_NAME;}
        if(action==ADMIN_CHECK){return transfer.session.read_status_for(ADMIN_TRANSFER_TIMEOUT);}
        return transfer.session.read_status();
    }

    int run(int port,int action,int path[1024],int length,int result[1]){
        int unused[1];int status;
        status=this.begin(port,action,unused,0);
        if(status!=ADMIN_OK){return status;}
        if(action==ADMIN_FILE || action==ADMIN_IMAGE){return this.save_file(path,length);}
        return this.read_number(action,result);
    }

    int upload(int port,int path[1024],int length,int receipt[256]){
        File source;source.init();
        if(source.open(path,length,FILE_READ_REGULAR)!=0){return ADMIN_UNAVAILABLE;}
        int expected;expected=source.size();
        int status;status=ADMIN_TOO_LARGE;
        if(expected>=0 && expected<=ADMIN_MAX_BYTES){
            int unused[1];status=this.begin(port,ADMIN_PUT,unused,0);
            if(status==ADMIN_OK){status=transfer.send_file(source.handle,expected);}
        }
        if(source.close()!=0 && status==ADMIN_OK){status=ADMIN_UNAVAILABLE;}
        if(status!=ADMIN_OK){return status;}
        status=transfer.session.read_status();
        if(status!=ADMIN_OK){return status;}
        if(transfer.session.read_name(receipt)<1){return ADMIN_BAD_TRANSFER;}
        return ADMIN_OK;
    }

    int post_note(int port,int message[241],int length,int receipt[2]){
        if(length<1 || admin_safe_text(message,length,0)!=1){return ADMIN_BAD_REQUEST;}
        int unused[1];int status;
        status=this.begin(port,ADMIN_NOTE_POST,unused,0);
        if(status!=ADMIN_OK){return status;}
        if(transfer.session.send_text(message,length,0)!=1){return ADMIN_BAD_TRANSFER;}
        status=transfer.session.read_status();
        if(status!=ADMIN_OK){return status;}
        if(transfer.session.read_values(receipt,2)!=0){return ADMIN_BAD_TRANSFER;}
        return ADMIN_OK;
    }

    void close(){
        output.abort();
        transfer.session.close();
    }
};

#endif
