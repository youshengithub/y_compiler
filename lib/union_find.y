#ifndef __UNION_FIND_Y__
#define __UNION_FIND_Y__

#define DISJOINT_SET_CAPACITY 256

class DisjointSet{
    int parents[DISJOINT_SET_CAPACITY];
    int sizes[DISJOINT_SET_CAPACITY];
    int elements;
    int groups;

    int init(int count){
        if(count<0 || count>DISJOINT_SET_CAPACITY){return -1;}
        int i;
        for(i=0;i<count;i++){parents[i]=i;sizes[i]=1;}
        elements=count;
        groups=count;
        return 0;
    }

    int component_count(){
        return groups;
    }

    int root(int item){
        if(item<0 || item>=elements){return -1;}
        int next;
        while(parents[item]!=item){
            next=parents[item];
            parents[item]=parents[next];
            item=parents[item];
        }
        return item;
    }

    int connected(int first,int second){
        int a;int b;
        if(first<0 || first>=elements || second<0 || second>=elements){return -1;}
        a=this.root(first);
        b=this.root(second);
        if(a==b){return 1;}
        return 0;
    }

    int component_size(int item){
        int parent;parent=this.root(item);
        if(parent<0){return -1;}
        return sizes[parent];
    }

    // Return 1 if two sets were merged, 0 if already joined, or -1 on invalid input.
    int merge(int first,int second){
        if(first<0 || first>=elements || second<0 || second>=elements){return -1;}
        int a;int b;int temporary;
        a=this.root(first);b=this.root(second);
        if(a==b){return 0;}
        if(sizes[a]<sizes[b]){temporary=a;a=b;b=temporary;}
        parents[b]=a;
        sizes[a]+=sizes[b];
        groups--;
        return 1;
    }
};

#endif
