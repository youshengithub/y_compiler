#ifndef __TEXT_LINE_Y__
#define __TEXT_LINE_Y__

#include <terminal.y>
#include <string.y>
#include <decimal.y>

#define TEXT_LINE_END 0
#define TEXT_LINE_READY 1
#define TEXT_LINE_TRUNCATED -1
#define TEXT_LINE_INVALID -2
#define TEXT_LINE_SHORT -3

class TextLineReader{
    Terminal terminal;
    int text[1024];
    int count;
    int position;
    int ready;

    int init(int stream){
        count=0;
        position=0;
        ready=0;
        return terminal.init(stream);
    }

    // A truncated line is drained by the terminal. The following read starts fresh.
    int read(){
        int result[1];int status;
        ready=0;count=0;position=0;
        status=terminal.try_read_line(text,1024,result);
        if(status==(-1)){return TEXT_LINE_END;}
        if(status!=1){return TEXT_LINE_TRUNCATED;}
        count=result[0];ready=1;
        return TEXT_LINE_READY;
    }

    int space(int point){
        if(point==32 || (point>=9 && point<=13)){return 1;}
        return 0;
    }

    int token_bounds(int bounds[2]){
        if(ready==0){return TEXT_LINE_INVALID;}
        int start;start=position;
        while(start<count && this.space(text[start])==1){start++;}
        int end;end=start;
        while(end<count && this.space(text[end])==0){end++;}
        bounds[0]=start;bounds[1]=end;
        if(end==start){return TEXT_LINE_END;}
        return TEXT_LINE_READY;
    }

    // Return 1 for a token, 0 at line end, or TEXT_LINE_SHORT for small output.
    // Short buffers leave the cursor, destination and size unchanged.
    int next_word(int output[1024], int capacity, int size[1]){
        int bounds[2];int status;status=this.token_bounds(bounds);
        if(status!=TEXT_LINE_READY){return status;}
        int start;int length;start=bounds[0];length=bounds[1]-start;
        if(capacity<0){return TEXT_LINE_INVALID;}
        if(capacity<=length){return TEXT_LINE_SHORT;}
        int i;
        for(i=0;i<length;i++){output[i]=text[start+i];}
        output[length]=0;size[0]=length;
        position=bounds[1];
        return TEXT_LINE_READY;
    }

    int next_fixed(int scale,int result[1]){
        int bounds[2];int status;status=this.token_bounds(bounds);
        if(status!=TEXT_LINE_READY){return status;}
        if(scale<0 || scale>18){return TEXT_LINE_INVALID;}
        int start;start=bounds[0];
        if(parse_fixed(&text[start],bounds[1]-start,scale,result)!=1){return TEXT_LINE_INVALID;}
        position=bounds[1];
        return TEXT_LINE_READY;
    }
};

#endif
