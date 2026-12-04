#ifndef __TEXT_BUILDER_Y__
#define __TEXT_BUILDER_Y__

#include <string.y>

class StringBuilder{
    int cells[1024];
    int used;

    void init(){
        used=0;
    }

    int length(){
        return used;
    }

    int truncate(int length){
        if(length<0 || length>used){return -1;}
        used=length;
        return 0;
    }

    // The count includes any zero scalars in the input span.
    int append(int points[1024], int count){
        if(count<0){return -1;}
        if(count>1023-used){return -2;}
        int i;int point;
        for(i=0;i<count;i++){
            point=points[i];
            if(point<0 || point>1114111 || (point>=55296 && point<=57343)){return -1;}
        }
        for(i=0;i<count;i++){cells[used+i]=points[i];}
        used+=count;
        return count;
    }

    int append_char(int point){
        int single[1];single[0]=point;
        return this.append(single,1);
    }

    int append_int(int value){
        int text[21];int size;
        size=int_to_str_checked(value,text,21);
        return this.append(text,size);
    }

    // Copy the full span and a trailing zero, returning the scalar count.
    int copy_to(int output[1024], int capacity){
        if(capacity<0){return -1;}
        if(capacity<=used){return -2;}
        int i;
        for(i=0;i<used;i++){output[i]=cells[i];}
        output[used]=0;
        return used;
    }
};

#endif
