#ifndef __ALGORITHM_Y__
#define __ALGORITHM_Y__

void heap_sift_down(int data[256], int root, int count){
    int child;
    int temp;
    child=root*2+1;
    while(child<count){
        if(child+1<count){
            if(data[child]<data[child+1]){
                child++;
            }
        }
        if(data[root]>=data[child]){
            return;
        }
        temp=data[root];
        data[root]=data[child];
        data[child]=temp;
        root=child;
        child=root*2+1;
    }
}

void sort_ints(int data[256], int count){
    if(count<2){return;}
    int ordered;ordered=1;
    while(ordered<count && data[ordered-1]<=data[ordered]){
        ordered++;
    }
    if(ordered==count){return;}
    int root;
    root=count/2-1;
    while(root>=0){
        heap_sift_down(data,root,count);
        root--;
    }
    int end;
    int temp;
    end=count-1;
    while(end>0){
        temp=data[0];
        data[0]=data[end];
        data[end]=temp;
        heap_sift_down(data,0,end);
        end--;
    }
}

int lower_bound(int data[256], int count, int value){
    int first;
    int last;
    int middle;
    first=0;
    last=count;
    while(first<last){
        middle=first+(last-first)/2;
        if(data[middle]<value){
            first=middle+1;
        }else{
            last=middle;
        }
    }
    return first;
}

int upper_bound(int data[256], int count, int value){
    if(count<1){return 0;}
    if(value==9223372036854775807){return count;}
    return lower_bound(data,count,value+1);
}

int binary_search(int data[256], int count, int value){
    int index;
    index=lower_bound(data,count,value);
    if(index<count){
        if(data[index]==value){return index;}
    }
    return 0-1;
}

class IntVector{
    int values[256];
    int count;

    void init(){
        count=0;
    }

    int length(){
        return count;
    }

    int push(int value){
        if(count>=256){return 0;}
        values[count]=value;
        count++;
        return 1;
    }

    int at(int index, int result[1]){
        if(index<0 || index>=count){return 0;}
        result[0]=values[index];
        return 1;
    }

    int set(int index, int value){
        if(index<0 || index>=count){return 0;}
        values[index]=value;
        return 1;
    }

    int insert(int index, int value){
        if(index<0 || index>count || count>=256){return 0;}
        int i;i=count;
        while(i>index){
            values[i]=values[i-1];
            i--;
        }
        values[index]=value;
        count++;
        return 1;
    }

    int remove_at(int index, int result[1]){
        if(index<0 || index>=count){return 0;}
        int removed;removed=values[index];
        count--;
        while(index<count){
            values[index]=values[index+1];
            index++;
        }
        result[0]=removed;
        return 1;
    }

    void sort(){
        sort_ints(values,count);
    }

    // Sort, compact duplicates in place, and return the resulting length.
    int sort_unique(){
        this.sort();
        if(count<2){return count;}
        int kept;kept=1;
        int i;
        for(i=1;i<count;i++){
            if(values[i]!=values[kept-1]){
                values[kept]=values[i];
                kept++;
            }
        }
        count=kept;
        return count;
    }

    // Write the half-open matching range and return its length.
    int equal_range(int value, int range[2]){
        range[0]=lower_bound(values,count,value);
        range[1]=upper_bound(values,count,value);
        return range[1]-range[0];
    }

    int find_sorted(int value){
        return binary_search(values,count,value);
    }
};

class IntQueue{
    int values[256];
    int head;
    int tail;
    int count;

    void init(){
        head=0;
        tail=0;
        count=0;
    }

    int length(){
        return count;
    }

    int push(int value){
        if(count>=256){return 0;}
        values[tail]=value;
        tail=(tail+1)%256;
        count++;
        return 1;
    }

    int peek(int result[1]){
        if(count==0){return 0;}
        result[0]=values[head];
        return 1;
    }

    int pop(int result[1]){
        if(count==0){return 0;}
        result[0]=values[head];
        head=(head+1)%256;
        count--;
        return 1;
    }
};

// Bounded priority queue. The greatest value is removed first.
class IntMaxHeap{
    int values[256];
    int count;

    void init(){
        count=0;
    }

    int length(){
        return count;
    }

    int push(int value){
        if(count>=256){return 0;}
        int child;child=count;
        int parent;
        while(child>0){
            parent=(child-1)/2;
            if(values[parent]>=value){break;}
            values[child]=values[parent];
            child=parent;
        }
        values[child]=value;
        count++;
        return 1;
    }

    int peek(int result[1]){
        if(count==0){return 0;}
        result[0]=values[0];
        return 1;
    }

    int pop(int result[1]){
        if(count==0){return 0;}
        int maximum;maximum=values[0];
        count--;
        if(count>0){
            values[0]=values[count];
            heap_sift_down(values,0,count);
        }
        result[0]=maximum;
        return 1;
    }
};

#endif
