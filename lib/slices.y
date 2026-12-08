#ifndef __SLICES_Y__
#define __SLICES_Y__

#include <algorithm.y>
#include <memory.y>
#include <real.y>
#include <stdio.y>
#include <string.y>

// Returns the number of copied elements, or -1 without writing on invalid lengths.
// The source and destination may overlap.
int copy_slice(int destination[], const int source[], int count=len(source)){
    if(count<0 || count>len(source) || count>len(destination)){return -1;}
    if(count==0){return 0;}
    return array_move_view(&destination[0],source[:count]);
}

void fill_slice(int values[], int value){
    for(ref item in values){item=value;}
}

void sort_slice(int values[]){
    if(len(values)>1){sort_ints(&values[0],len(values));}
}

int lower_bound_slice(int sorted[], int value){
    if(len(sorted)==0){return 0;}
    return lower_bound(&sorted[0],len(sorted),value);
}

int upper_bound_slice(int sorted[], int value){
    if(len(sorted)==0){return 0;}
    return upper_bound(&sorted[0],len(sorted),value);
}

int binary_search_slice(int sorted[], int value){
    if(len(sorted)==0){return -1;}
    return binary_search(&sorted[0],len(sorted),value);
}

// Text ends at the first zero cell, or at the end of the slice.
int text_length(int text[]){
    asm("HOST text_length\n");
    return EAX;
}

int text_compare(int left[], int right[]){
    int a=text_length(left);
    int b=text_length(right);
    int count=a;
    if(b<count){count=b;}
    for(int i=0;i<count;i++){
        if(left[i]<right[i]){return -1;}
        if(left[i]>right[i]){return 1;}
    }
    if(a<b){return -1;}
    if(a>b){return 1;}
    return 0;
}

// Copy or append including a final zero. Returns characters written, or -1
// without modifying the destination if the complete result cannot fit.
int text_copy(int destination[], int source[]){
    int count=text_length(source);
    if(len(destination)<=count){return -1;}
    if(copy_slice(destination,source,count)<0){return -1;}
    destination[count]=0;
    return count;
}

int text_append(int destination[], int source[]){
    int used=text_length(destination);
    return text_copy(slice(destination,used,len(destination)-used),source);
}

int parse_int_text(int text[], ref int value){
    int count=text_length(text);
    if(count==0){return 0;}
    return parse_int(&text[0],count,&value);
}

int parse_real_text(int text[], ref real value){
    int count=text_length(text);
    if(count==0){return 0;}
    return parse_real(&text[0],count,&value);
}

int format_int_text(int value, int text[]){
    if(len(text)==0){return -1;}
    return int_to_str_checked(value,&text[0],len(text));
}

int format_real_text(real value, int text[], int digits=17){
    if(digits<1 || digits>17){return -1;}
    if(len(text)==0){return -2;}
    return format_real(value,digits,&text[0],len(text));
}

void print_text(int text[]){
    int count=text_length(text);
    if(count>0){print_str(&text[0],count);}
}

void print_line(int text[]){
    print_text(text);
    println();
}

#endif
