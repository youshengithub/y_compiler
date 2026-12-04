#ifndef __DELIMITED_TEXT_Y__
#define __DELIMITED_TEXT_Y__

#include <utf8.y>

#define PART_END 0
#define PART_FOUND 1
#define PART_INVALID -1
#define PART_SHORT -2

class TextSplitter{
    int codepoints[4096];
    int count;
    int position;
    int sep;
    int active;
    int loaded;

    void init(){
        count=0;position=0;sep=0;active=0;loaded=0;
    }

    int assign(int input[4096],int length,int separator){
        if(length<0 || length>4096 || utf8_width(separator)<0){return PART_INVALID;}
        int i;int value;
        for(i=0;i<length;i++){
            value=input[i];
            if(utf8_width(value)<0){return PART_INVALID;}
        }
        for(i=0;i<length;i++){codepoints[i]=input[i];}
        count=length;
        position=0;
        sep=separator;
        active=1;loaded=1;
        return 0;
    }

    int rewind(){
        if(loaded==0){return PART_INVALID;}
        position=0;
        active=1;
        return 0;
    }

    // Empty fields, including a trailing one, are returned with size 0.
    int next(int output[4097],int capacity,int size[1]){
        if(capacity<1){return PART_INVALID;}
        if(active==0){return PART_END;}
        int end;end=position;
        while(end<count && codepoints[end]!=sep){end++;}
        int length;length=end-position;
        if(capacity<=length){return PART_SHORT;}
        int i;
        for(i=0;i<length;i++){output[i]=codepoints[position+i];}
        output[length]=0;
        size[0]=length;
        if(end==count){active=0;}
        else{position=end+1;}
        return PART_FOUND;
    }
};

#endif
