#ifndef __ARGUMENTS_Y__
#define __ARGUMENTS_Y__

#include <system.y>
#include <string.y>
#include <memory.y>

#define ARG_END 0
#define ARG_POSITIONAL 1
#define ARG_LONG_OPTION 2
#define ARG_SHORT_OPTION 3
#define ARG_READ_ERROR -1
#define ARG_SHORT_BUFFER -2

class ArgumentReader{
    int text[1024];
    int count;
    int cursor;
    int options;
    int current;
    int split;

    void init(){
        count=0;
        cursor=0;
        options=1;
        current=ARG_END;
        split=0;
    }

    int next(){
        current=ARG_END;
        if(cursor>=args_count()){return ARG_END;}
        count=read_arg(cursor,text,1024);
        cursor++;
        if(count<0){return count;}

        if(options!=0 && count==2 && text[0]==45 && text[1]==45){
            options=0;
            return this.next();
        }
        current=ARG_POSITIONAL;
        split=count;
        if(options!=0 && count>1 && text[0]==45){
            if(text[1]==45 && count>2 && text[2]!=61){
                current=ARG_LONG_OPTION;
                int i;
                for(i=2;i<count;i++){if(text[i]==61){split=i;break;}}
            }else{
                if(count==2 && is_alpha(text[1])==1){current=ARG_SHORT_OPTION;}
            }
        }
        return current;
    }

    int copy_part(int start,int end,int output[1024],int capacity){
        if(start<0 || end<start || end>count || end>=1024){return ARG_READ_ERROR;}
        int length;length=end-start;
        if(capacity<=length){return ARG_SHORT_BUFFER;}
        int destination;destination=&output[0];
        if(destination<0 || destination>=100000-length){return ARG_READ_ERROR;}
        if(array_move(output,&text[start],length)!=length){return ARG_READ_ERROR;}
        output[length]=0;
        return length;
    }

    // A positional argument is its own name. Option names exclude dashes.
    int name(int output[1024], int capacity){
        if(current==ARG_END){return ARG_READ_ERROR;}
        int start;start=0;
        if(current==ARG_LONG_OPTION){start=2;}
        if(current==ARG_SHORT_OPTION){start=1;}
        return this.copy_part(start,split,output,capacity);
    }

    int has_value(){
        if(current==ARG_LONG_OPTION && split<count){return 1;}
        return 0;
    }

    // For --option=value, read the attached value, including an empty one.
    // Otherwise consume the following raw argument, allowing negative numbers.
    int take_value(int output[1024], int capacity){
        if(current!=ARG_LONG_OPTION && current!=ARG_SHORT_OPTION){return ARG_READ_ERROR;}
        int size;
        if(this.has_value()==1){
            size=this.copy_part(split+1,count,output,capacity);
        }else{
            if(cursor>=args_count()){return ARG_READ_ERROR;}
            size=read_arg(cursor,output,capacity);
            if(size>=0){cursor++;}
        }
        if(size>=0){current=ARG_END;}
        return size;
    }
};

#endif
