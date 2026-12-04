#ifndef __BIT_SET_Y__
#define __BIT_SET_Y__

#define BIT_SET_CAPACITY 1024

class BitSet{
    int words[17];
    int masks[63];
    int limit;
    int count;

    int init(int size){
        if(size<0 || size>BIT_SET_CAPACITY){return -1;}
        int i;
        for(i=0;i<17;i++){words[i]=0;}
        masks[0]=1;
        for(i=1;i<63;i++){masks[i]=masks[i-1]*2;}
        limit=size;count=0;
        return 0;
    }

    int size(){
        return count;
    }

    int mask(int point){
        int span;span=point%63;
        return masks[span];
    }

    int add(int point){
        if(point<0 || point>=limit){return -1;}
        int slot;slot=point/63;
        int bit;bit=this.mask(point);
        if((words[slot]&bit)!=0){return 0;}
        words[slot]=words[slot]|bit;
        count++;
        return 1;
    }

    int contains(int point){
        if(point<0 || point>=limit){return -1;}
        int slot;slot=point/63;
        if((words[slot]&this.mask(point))!=0){return 1;}
        return 0;
    }

    int remove(int point){
        if(point<0 || point>=limit){return -1;}
        int slot;slot=point/63;
        int bit;bit=this.mask(point);
        if((words[slot]&bit)==0){return 0;}
        words[slot]=words[slot]^bit;
        count--;
        return 1;
    }

    // Return the new membership or -1 for an out-of-range point.
    int toggle(int point){
        if(point<0 || point>=limit){return -1;}
        int slot;slot=point/63;
        int bit;bit=this.mask(point);
        words[slot]=words[slot]^bit;
        if((words[slot]&bit)!=0){count++;return 1;}
        count--;
        return 0;
    }

    int next_matching(int after,int invert){
        if(after<(-1) || after>=limit-1){return -1;}
        int slot;int first;int bits;
        first=after+1;
        slot=first/63;
        bits=(words[slot]^invert)/this.mask(first);
        while(first<limit){
            if(bits==0){
                slot++;
                first=slot*63;
                if(first>=limit){break;}
                bits=words[slot]^invert;
            }else{
                if((bits&1)!=0){return first;}
                first++;
                bits=bits/2;
            }
        }
        return -1;
    }
    int next_set(int after){
        return this.next_matching(after,0);
    }

    int next_unset(int after){
        return this.next_matching(after,9223372036854775807);
    }
};

#endif
