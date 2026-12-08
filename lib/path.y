#ifndef __PATH_Y__
#define __PATH_Y__

#include <system.y>
#include <path_rules.y>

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
        extra=path_rules::needs_separator(path[0],path[length-1],length,windows);
    }
    if(count>capacity-length-1-extra){return PATH_SHORT_BUFFER;}

    int i;int point;
    for(i=0;i<count;i++){
        point=name[i];
        if(path_rules::valid_point(point,windows)==0){return PATH_INVALID_COMPONENT;}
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
