#ifndef __PATH_Y__
#define __PATH_Y__

#include <system.y>

#define PATH_INVALID_COMPONENT -1
#define PATH_SHORT_BUFFER -2

// Append one filesystem name. Capacity includes the trailing zero.
// On error, path is left unchanged.
int path_append_component(int path[4096], int length, int capacity, int name[256], int count){
    if(length<0 || capacity<1 || length>=capacity || count<1){
        return PATH_INVALID_COMPONENT;
    }
    if(count==1 && name[0]==46){return PATH_INVALID_COMPONENT;}
    if(count==2 && name[0]==46 && name[1]==46){return PATH_INVALID_COMPONENT;}

    int windows;windows=0;
    if(host_platform()==1){windows=1;}
    int separator;separator=47;
    if(windows==1){separator=92;}
    int extra;extra=0;
    if(length>0){
        if(path[length-1]!=47 && (windows==0 || path[length-1]!=92)){extra=1;}
        // "C:leaf" stays relative to the current directory on drive C.
        if(windows==1 && length==2 && path[1]==58 &&
           ((path[0]>=65 && path[0]<=90) || (path[0]>=97 && path[0]<=122))){extra=0;}
    }
    if(count>capacity-length-1-extra){return PATH_SHORT_BUFFER;}

    int i;int point;
    for(i=0;i<count;i++){
        point=name[i];
        if(point<=0 || point>1114111 || (point>=55296 && point<=57343) || point==47){
            return PATH_INVALID_COMPONENT;
        }
        if(windows==1 && (point==92 || point==58)){return PATH_INVALID_COMPONENT;}
    }
    if(extra==1){
        path[length]=separator;
        length++;
    }
    for(i=0;i<count;i++){
        path[length+i]=name[i];
    }
    path[length+count]=0;
    return length+count;
}

#endif
