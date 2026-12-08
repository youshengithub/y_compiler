#ifndef __NUMBER_BUFFER_Y__
#define __NUMBER_BUFFER_Y__

#include <byte_buffer.y>

#define NUMBER_BUFFER_MAX_ELEMENTS (BYTE_BUFFER_MAX_BYTES/8)
#define NUMBER_BUFFER_READ 11
#define NUMBER_BUFFER_WRITE 12
#define NUMBER_BUFFER_APPEND 13

int store_number_cells<T:numeric>(int operation,int handle,int offset,const T values[]) {
    asm("HOST byte_buffer_call\n");
    return EAX;
}

// One packed host allocation. The typed wrappers validate Y slice capacities.
class NumberBufferStorage{
    private ByteBuffer bytes;

    int open(int capacity){
        if(capacity<0 || capacity>NUMBER_BUFFER_MAX_ELEMENTS){return -1;}
        return bytes.open(capacity*8);
    }

    int length() const {
        return bytes.size()/8;
    }

    int resize(int length){
        if(length<0 || length>NUMBER_BUFFER_MAX_ELEMENTS){return -1;}
        return bytes.resize(length*8);
    }

    int transfer(int operation,int offset,int address,int count){
        return byte_buffer_call(operation,bytes.handle,offset,address,count);
    }

    int store<T:numeric>(int operation,int offset,const T values[]) {
        return store_number_cells<T>(operation,bytes.handle,offset,values);
    }

    int read_cells(int offset,int address,int count) const {
        return byte_buffer_call(NUMBER_BUFFER_READ,bytes.handle,offset,address,count);
    }

    int copy_cells(int destination, int start, int count) {
        int size=this.length();
        if(destination<0 || destination>size || start<0 || start>size
           || count<0 || count>size-destination || count>size-start) { return -1; }
        int source[2]=[bytes.handle,start*8];
        auto copied=byte_buffer_call(BYTE_BUFFER_COPY,bytes.handle,destination*8,&source[0],count*8);
        return (copied<0)?-1:copied/8;
    }

    int close(){
        return bytes.close();
    }
};

class NumberBuffer<T:numeric>{
    private NumberBufferStorage storage;

    int open(int capacity=0){return storage.open(capacity);}
    int length() const {return storage.length();}
    int resize(int length){return storage.resize(length);}
    int close(){return storage.close();}

    int get(int index,ref T value) const {return storage.read_cells(index,&value,1);}
    int set(int index,T value){return storage.transfer(NUMBER_BUFFER_WRITE,index,&value,1);}
    int append(T value){return storage.transfer(NUMBER_BUFFER_APPEND,0,&value,1);}
    int copy_cells(int destination,int start,int count){return storage.copy_cells(destination,start,count);}

    int extend(const T values[]){
        return storage.store(NUMBER_BUFFER_APPEND,0,values);
    }

    int read(int start,T output[],int count=len(output)) const {
        if(count<0 || count>len(output)){return -1;}
        int address=0;
        if(count>0){address=&output[0];}
        return storage.read_cells(start,address,count);
    }

    int write(int start,const T values[],int count=len(values)){
        if(count<0 || count>len(values)){return -1;}
        return storage.store(NUMBER_BUFFER_WRITE,start,values[:count]);
    }
};

typedef NumberBuffer<int> IntBuffer;
typedef NumberBuffer<real> RealBuffer;

#endif
