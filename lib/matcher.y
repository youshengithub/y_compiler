#ifndef __MATCHER_Y__
#define __MATCHER_Y__

#include <string.y>

class StringMatcher{
    int pattern[256];
    int prefix[256];
    int length;

    void init(){
        length=0;
    }

    int set_pattern(int points[256], int count){
        if(count<0 || count>256){return -1;}
        int i;
        for(i=0;i<count;i++){pattern[i]=points[i];}
        length=count;
        string_prefix_table(pattern,length,prefix);
        return 0;
    }

    int find(int points[256], int count){
        return string_find_prepared(points,count,pattern,length,prefix);
    }
};

#endif
