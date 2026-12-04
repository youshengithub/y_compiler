#ifndef __MAP_Y__
#define __MAP_Y__

int int_map_slot(int key){
    return (key%257)&255;
}

class IntMap{
    int keys[256];
    int values[256];
    int occupied[256];
    int count;

    void init(){
        int slot;
        for(slot=0;slot<256;slot++){occupied[slot]=0;}
        count=0;
    }

    int size(){
        return count;
    }

    int find_slot(int key){
        int slot;slot=int_map_slot(key);
        int checked;
        for(checked=0;checked<256;checked++){
            if(occupied[slot]==0 || keys[slot]==key){return slot;}
            slot=(slot+1)&255;
        }
        return -1;
    }

    // Return 1 for a new key, 0 for a replacement, or -1 if full.
    int put(int key, int value){
        int slot;slot=this.find_slot(key);
        if(slot<0){return -1;}
        values[slot]=value;
        if(occupied[slot]!=0){return 0;}
        keys[slot]=key;
        occupied[slot]=1;
        count++;
        return 1;
    }

    int get(int key, int result[1]){
        int slot;slot=this.find_slot(key);
        if(slot<0 || occupied[slot]==0){return 0;}
        result[0]=values[slot];
        return 1;
    }

    int contains(int key){
        int slot;slot=this.find_slot(key);
        if(slot<0){return 0;}
        return occupied[slot];
    }

    int remove(int key){
        int gap;gap=this.find_slot(key);
        if(gap<0 || occupied[gap]==0){return 0;}
        occupied[gap]=0;
        count--;

        // Move entries whose original probe sequence crossed the vacated slot.
        int slot;slot=(gap+1)&255;
        int checked;int home;
        for(checked=0;checked<255 && occupied[slot]!=0;checked++){
            home=int_map_slot(keys[slot]);
            if(((gap-home)&255)<((slot-home)&255)){
                keys[gap]=keys[slot];
                values[gap]=values[slot];
                occupied[gap]=1;
                occupied[slot]=0;
                gap=slot;
            }
            slot=(slot+1)&255;
        }
        return 1;
    }
};

#endif
