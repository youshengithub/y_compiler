#ifndef __TEXT_BUILDER_Y__
#define __TEXT_BUILDER_Y__

#include <string.y>
#include <memory.y>
#include <utf8.y>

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
    int append(const int points[], int count){
        if(count<0 || count>len(points)){return -1;}
        if(count>1023-used){return -2;}
        for(int i=0;i<count;i++){
            if(utf8_width(points[i])<0){return -1;}
        }
        if(count>0 && array_move_view(&cells[used],points[:count])!=count){return -1;}
        used+=count;
        return count;
    }

    int append(text value){
        int count=len(value);
        if(count>1023-used){return -2;}
        for(auto index,auto point in value){cells[used+index]=point;}
        used+=count;
        return count;
    }

    int append_char(int point){
        if(used>=1023){return -2;}
        if(utf8_width(point)<0){return -1;}
        cells[used]=point;
        used++;
        return 1;
    }

    int append_int(int value){
        int text[21];int size;
        size=int_to_str_checked(value,text,21);
        return this.append(text,size);
    }

    // Copy the full span and a trailing zero, returning the scalar count.
    int copy_to(int output[], int capacity){
        if(capacity<0){return -1;}
        if(capacity<=used || len(output)<=used){return -2;}
        if(used>0 && array_move(&output[0],&cells[0],used)!=used){return -1;}
        output[used]=0;
        return used;
    }
};

#endif
