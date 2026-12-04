#ifndef __REMOTE_ADMIN_AUDIT_Y__
#define __REMOTE_ADMIN_AUDIT_Y__

#include "remote_admin_protocol.y"

#define ADMIN_AUDIT_CAPACITY 32

class AdminAudit{
    int events[160];
    int next;
    int count;
    int requests;
    int succeeded;
    int sent;
    int received;

    void add(int operation,int status,int bytes,int elapsed){
        int start;start=next*5;
        events[start]=unix_millis();events[start+1]=operation;
        events[start+2]=status;events[start+3]=bytes;events[start+4]=elapsed;
        next=(next+1)%ADMIN_AUDIT_CAPACITY;
        if(count<ADMIN_AUDIT_CAPACITY){count++;}
        requests++;
        if(status==ADMIN_OK){
            succeeded++;
            if(operation==ADMIN_FILE || operation==ADMIN_IMAGE || operation==ADMIN_GET){sent+=bytes;}
            if(operation==ADMIN_PUT){received+=bytes;}
        }
    }

    int read(int index,int record[5]){
        if(index<0 || index>=count){return -1;}
        int slot;slot=(next-count+ADMIN_AUDIT_CAPACITY+index)%ADMIN_AUDIT_CAPACITY;
        if(array_move(record,&events[slot*5],5)!=5){return -1;}
        return 0;
    }
};

#endif
