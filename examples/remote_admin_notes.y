#ifndef __REMOTE_ADMIN_NOTES_Y__
#define __REMOTE_ADMIN_NOTES_Y__

#include "remote_admin_protocol.y"

class AdminNotes{
    int messages[3840];
    int timestamps[16];
    int sizes[16];
    int next;
    int count;
    int sequence;

    int append(int points[241],int length,int receipt[2]){
        if(length<1 || admin_safe_text(points,length,0)!=1){return -1;}
        if(array_move(&messages[next*ADMIN_TEXT_LIMIT],points,length)!=length){return -1;}
        sequence++;
        timestamps[next]=unix_millis();sizes[next]=length;
        receipt[0]=sequence;receipt[1]=timestamps[next];
        next=(next+1)%ADMIN_NOTES_LIMIT;
        if(count<ADMIN_NOTES_LIMIT){count++;}
        return 0;
    }

    int read(int index,int metadata[2],int points[241]){
        if(index<0 || index>=count){return -1;}
        int slot;int length;
        slot=(next-count+ADMIN_NOTES_LIMIT+index)%ADMIN_NOTES_LIMIT;
        length=sizes[slot];
        if(array_move(points,&messages[slot*ADMIN_TEXT_LIMIT],length)!=length){return -1;}
        points[length]=0;
        metadata[0]=sequence-count+index+1;metadata[1]=timestamps[slot];
        return length;
    }
};

#endif
