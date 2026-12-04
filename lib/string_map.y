#ifndef __STRING_MAP_Y__
#define __STRING_MAP_Y__

#define STRING_MAP_CAPACITY 128
#define STRING_MAP_KEY_LENGTH 64

int string_map_hash(int key[64], int length){
    int hash;hash=212627;
    int i;
    for(i=0;i<length;i++){hash=(hash*65599+(key[i]&2147483647))%2147483647;}
    return hash^(hash/256);
}

class StringIntMap{
    int keys[8192];
    int lengths[STRING_MAP_CAPACITY];
    int hashes[STRING_MAP_CAPACITY];
    int values[STRING_MAP_CAPACITY];
    int occupied[STRING_MAP_CAPACITY];
    int count;

    void init(){
        int i;
        for(i=0;i<STRING_MAP_CAPACITY;i++){occupied[i]=0;}
        count=0;
    }

    int size(){
        return count;
    }

    int equal_at(int slot, int key[64], int length){
        int start;start=slot*STRING_MAP_KEY_LENGTH;
        int i;
        for(i=0;i<length;i++){
            if(keys[start+i]!=key[i]){return 0;}
        }
        return 1;
    }

    int find_slot(int key[64], int length, int hash){
        int slot;slot=hash&(STRING_MAP_CAPACITY-1);
        int checked;
        for(checked=0;checked<STRING_MAP_CAPACITY;checked++){
            if(occupied[slot]==0){return slot;}
            if(hashes[slot]==hash && lengths[slot]==length && this.equal_at(slot,key,length)!=0){
                return slot;
            }
            slot=(slot+1)&(STRING_MAP_CAPACITY-1);
        }
        return -1;
    }

    // Return 1 for a new key, 0 for a replacement, or -1 for invalid input or a full map.
    int put(int key[64], int length, int value){
        if(length<0 || length>STRING_MAP_KEY_LENGTH){return -1;}
        int hash;hash=string_map_hash(key,length);
        int slot;slot=this.find_slot(key,length,hash);
        if(slot<0){return -1;}
        values[slot]=value;
        if(occupied[slot]!=0){return 0;}
        int start;start=slot*STRING_MAP_KEY_LENGTH;
        int i;
        for(i=0;i<length;i++){keys[start+i]=key[i];}
        lengths[slot]=length;
        hashes[slot]=hash;
        occupied[slot]=1;
        count++;
        return 1;
    }

    // Return 1 when found, 0 when absent, or -1 for an invalid length.
    int get(int key[64], int length, int result[1]){
        if(length<0 || length>STRING_MAP_KEY_LENGTH){return -1;}
        int slot;slot=this.find_slot(key,length,string_map_hash(key,length));
        if(slot<0 || occupied[slot]==0){return 0;}
        result[0]=values[slot];
        return 1;
    }

    int contains(int key[64], int length){
        int value[1];
        return this.get(key,length,value);
    }

    void move_entry(int to, int from){
        int target;int source;int length;
        target=to*STRING_MAP_KEY_LENGTH;
        source=from*STRING_MAP_KEY_LENGTH;
        length=lengths[from];
        int i;
        for(i=0;i<length;i++){keys[target+i]=keys[source+i];}
        lengths[to]=length;
        hashes[to]=hashes[from];
        values[to]=values[from];
        occupied[to]=1;
        occupied[from]=0;
    }

    // Pass -1 for the first occupied slot. Mutation may change slot numbers.
    int next_slot(int previous){
        if(previous<(-1) || previous>=STRING_MAP_CAPACITY){return -1;}
        int i;
        for(i=previous+1;i<STRING_MAP_CAPACITY;i++){
            if(occupied[i]!=0){return i;}
        }
        return -1;
    }

    // Return the key length. Capacity includes its trailing zero.
    int read_entry(int slot, int key[65], int capacity, int result[1]){
        if(slot<0 || slot>=STRING_MAP_CAPACITY || occupied[slot]==0){return -1;}
        int length;length=lengths[slot];
        if(capacity<=length){return -2;}
        int start;start=slot*STRING_MAP_KEY_LENGTH;
        int i;
        for(i=0;i<length;i++){key[i]=keys[start+i];}
        key[length]=0;
        result[0]=values[slot];
        return length;
    }

    int remove(int key[64], int length){
        if(length<0 || length>STRING_MAP_KEY_LENGTH){return -1;}
        int gap;gap=this.find_slot(key,length,string_map_hash(key,length));
        if(gap<0 || occupied[gap]==0){return 0;}
        occupied[gap]=0;
        count--;
        int mask;mask=STRING_MAP_CAPACITY-1;
        int slot;slot=(gap+1)&mask;
        int checked;int home;
        for(checked=0;checked<mask && occupied[slot]!=0;checked++){
            home=hashes[slot]&mask;
            if(((gap-home)&mask)<((slot-home)&mask)){
                this.move_entry(gap,slot);
                gap=slot;
            }
            slot=(slot+1)&mask;
        }
        return 1;
    }
};

#endif
