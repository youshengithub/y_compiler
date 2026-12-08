#ifndef __CLI_TABLE_Y__
#define __CLI_TABLE_Y__

#include <text_builder.y>

class TextColumns{
    StringBuilder line;
    int width;
    int columns;

    int init(int gap){
        if(gap<0 || gap>1023){return -1;}
        line.init();
        width=gap;
        columns=0;
        return 0;
    }

    int append(const int value[],int count,int field_width,int right){
        if(count<0 || count>len(value) || count>1023 || field_width<0 || field_width>1023 ||
           (right!=0 && right!=1)){return -1;}
        int padding;padding=0;
        if(count<field_width){padding=field_width-count;}
        int gap;gap=0;
        if(columns>0){gap=width;}
        if(gap+count+padding>1023-line.length()){return -2;}
        int i;
        for(i=0;i<count;i++){
            if(value[i]<32 || value[i]>1114111 ||
               (value[i]>=127 && value[i]<=159) ||
               (value[i]>=55296 && value[i]<=57343)){return -1;}
        }
        for(i=0;i<gap;i++){line.append_char(32);}
        if(right==1){for(i=0;i<padding;i++){line.append_char(32);}}
        line.append(value,count);
        if(right==0){for(i=0;i<padding;i++){line.append_char(32);}}
        columns++;
        return 0;
    }

    int append_int(int value,int field_width){
        int text[21];int count;count=int_to_str_checked(value,text,21);
        return this.append(text,count,field_width,1);
    }

    int append(text value,int field_width,bool align_right=false){
        int count=len(value);
        if(count>1023){return -1;}
        int points[1023];
        for(auto index,auto point in value){points[index]=point;}
        return this.append(points,count,field_width,(align_right)?1:0);
    }

    // Width is measured in Unicode scalars. The complete row is terminated.
    int copy_to(int text[],int capacity){
        return line.copy_to(text,capacity);
    }
};

#endif
