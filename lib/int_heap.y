#ifndef __INT_HEAP_Y__
#define __INT_HEAP_Y__

#define PRIORITY_QUEUE_CAPACITY 256

class StablePriorityQueue{
    int ranks[PRIORITY_QUEUE_CAPACITY];
    int ids[PRIORITY_QUEUE_CAPACITY];
    int ticket[PRIORITY_QUEUE_CAPACITY];
    int next_ticket;
    int length;

    void init(){
        length=0;
        next_ticket=0;
    }

    int size(){
        return length;
    }

    int before(int first,int second){
        if(ranks[first]!=ranks[second]){
            if(ranks[first]<ranks[second]){return 1;}
            return 0;
        }
        if(ticket[first]<ticket[second]){return 1;}
        return 0;
    }

    void swap(int a,int b){
        int value;
        value=ranks[a];ranks[a]=ranks[b];ranks[b]=value;
        value=ids[a];ids[a]=ids[b];ids[b]=value;
        value=ticket[a];ticket[a]=ticket[b];ticket[b]=value;
    }

    // Smaller priorities are returned first. Equal priorities retain FIFO order.
    int push(int priority,int payload){
        if(length==PRIORITY_QUEUE_CAPACITY || next_ticket==9223372036854775807){return 0;}
        int slot;int parent;
        slot=length;
        length++;
        ranks[slot]=priority;
        ids[slot]=payload;
        ticket[slot]=next_ticket;next_ticket++;
        while(slot>0){
            parent=(slot-1)/2;
            if(this.before(slot,parent)==0){break;}
            this.swap(slot,parent);slot=parent;
        }
        return 1;
    }

    // Return 1 and fill [priority, payload], or 0 and preserve the destination.
    int peek(int result[2]){
        if(length==0){return 0;}
        result[0]=ranks[0];result[1]=ids[0];
        return 1;
    }

    int pop(int result[2]){
        if(this.peek(result)==0){return 0;}
        length--;
        if(length==0){next_ticket=0;return 1;}
        ranks[0]=ranks[length];ids[0]=ids[length];ticket[0]=ticket[length];
        int slot;int child;slot=0;
        while(slot*2+1<length){
            child=slot*2+1;
            if(child+1<length && this.before(child+1,child)==1){child++;}
            if(this.before(child,slot)==0){break;}
            this.swap(slot,child);slot=child;
        }
        return 1;
    }
};

#endif
