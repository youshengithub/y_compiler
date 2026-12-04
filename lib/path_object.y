#ifndef __PATH_OBJECT_Y__
#define __PATH_OBJECT_Y__

#include <path.y>
#include <file.y>

#define HOST_PATH_CAPACITY 1024

class HostPath{
    int points[HOST_PATH_CAPACITY];
    int count;

    void init(){
        count=0;
        points[0]=0;
    }

    int length(){
        return count;
    }

    int assign(int text[1024], int length){
        if(length<0){return PATH_INVALID_COMPONENT;}
        if(length>=HOST_PATH_CAPACITY){return PATH_SHORT_BUFFER;}
        int i;int point;
        for(i=0;i<length;i++){
            point=text[i];
            if(point<1 || point>1114111 || (point>=55296 && point<=57343)){
                return PATH_INVALID_COMPONENT;
            }
        }
        for(i=0;i<length;i++){points[i]=text[i];}
        count=length;
        points[count]=0;
        return count;
    }

    int copy_to(int output[1024], int capacity){
        if(capacity<=count){return PATH_SHORT_BUFFER;}
        int i;
        for(i=0;i<=count;i++){output[i]=points[i];}
        return count;
    }

    int append(int name[256], int length){
        int updated;updated=path_append_component(points,count,HOST_PATH_CAPACITY,name,length);
        if(updated>=0){count=updated;}
        return updated;
    }

    int separator(int point,int windows){
        if(point==47 || (point==92 && windows==1)){return 1;}
        return 0;
    }

    // Copy the final component, ignoring trailing separators.
    // A path containing only separators has an empty final component.
    int basename(int output[1024], int capacity){
        int start;int end;int windows;
        windows=host_platform();
        start=0;end=count;
        if(count>=2 && points[1]==58 && windows==1 &&
           ((points[0]>=65 && points[0]<=90) || (points[0]>=97 && points[0]<=122))){
            start=2;
        }
        int limit;limit=start;
        while(end>limit && this.separator(points[end-1],windows)==1){end--;}
        start=end;
        while(start>limit && this.separator(points[start-1],windows)==0){start--;}
        int length;length=end-start;
        if(capacity<=length){return PATH_SHORT_BUFFER;}
        int i;
        for(i=0;i<length;i++){output[i]=points[start+i];}
        output[length]=0;
        return length;
    }

    int kind(){
        if(count<1){return PATH_INVALID_COMPONENT;}
        return file_path_kind(points,count);
    }
};

#endif
