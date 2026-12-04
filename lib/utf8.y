#ifndef __UTF8_Y__
#define __UTF8_Y__

#define UTF8_INVALID -1
#define UTF8_SHORT_BUFFER -2

int utf8_width(int point){
    if(point<0 || point>1114111 || (point>=55296 && point<=57343)){return UTF8_INVALID;}
    if(point<128){return 1;}
    if(point<2048){return 2;}
    if(point<65536){return 3;}
    return 4;
}

int utf8_encoded_size(int points[1024], int count){
    if(count<0 || count>100000){return UTF8_INVALID;}
    int size;size=0;
    int i;int width;
    for(i=0;i<count;i++){
        width=utf8_width(points[i]);
        if(width<0){return width;}
        size+=width;
    }
    return size;
}

int utf8_partial_overlap(int source, int count, int destination, int capacity){
    if(source==destination || count==0 || capacity==0){return 0;}
    if(source<destination+capacity && destination<source+count){return 1;}
    return 0;
}

// Return the byte count, or a negative status while preserving the output.
int utf8_encode(int points[1024], int count, int bytes[1024], int capacity){
    if(capacity<0){return UTF8_INVALID;}
    int size;size=utf8_encoded_size(points,count);
    if(size<0){return size;}
    if(size>capacity){return UTF8_SHORT_BUFFER;}
    if(utf8_partial_overlap(&points[0],count,&bytes[0],size)!=0){return UTF8_INVALID;}

    int first[5];first[2]=192;first[3]=224;first[4]=240;
    int offset;offset=size;
    int i;int j;int point;int width;
    for(i=count-1;i>=0;i--){
        point=points[i];
        width=utf8_width(point);
        offset-=width;
        if(width==1){
            bytes[offset]=point;
        }else{
            for(j=width-1;j>=1;j--){
                bytes[offset+j]=128+(point&63);
                point=point/64;
            }
            bytes[offset]=first[width]+point;
        }
    }
    return size;
}

int utf8_decode_scan(int bytes[1024], int count, int points[1024], int write){
    int position;position=0;
    int copied;copied=0;
    int lead;int width;int point;int minimum;int part;int i;
    while(position<count){
        lead=bytes[position];
        if(lead<0 || lead>244){return UTF8_INVALID;}
        if(lead<128){
            width=1;point=lead;minimum=0;
        }else{
            if(lead<194){return UTF8_INVALID;}
            if(lead<224){width=2;point=lead&31;minimum=128;}
            else{
                if(lead<240){width=3;point=lead&15;minimum=2048;}
                else{width=4;point=lead&7;minimum=65536;}
            }
        }
        if(width>count-position){return UTF8_INVALID;}
        for(i=1;i<width;i++){
            part=bytes[position+i];
            if(part<128 || part>191){return UTF8_INVALID;}
            point=point*64+(part&63);
        }
        if(point<minimum || utf8_width(point)<0){return UTF8_INVALID;}
        if(write==1){points[copied]=point;}
        copied++;
        position+=width;
    }
    return copied;
}

// Return the scalar count. Equal input and output bases support in-place decoding.
int utf8_decode(int bytes[1024], int count, int points[1024], int capacity){
    if(count<0 || count>100000 || capacity<0){return UTF8_INVALID;}
    int size;size=utf8_decode_scan(bytes,count,points,0);
    if(size<0){return size;}
    if(size>capacity){return UTF8_SHORT_BUFFER;}
    if(utf8_partial_overlap(&bytes[0],count,&points[0],size)!=0){return UTF8_INVALID;}
    return utf8_decode_scan(bytes,count,points,1);
}

#endif
