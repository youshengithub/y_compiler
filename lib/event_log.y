#ifndef __EVENT_LOG_Y__
#define __EVENT_LOG_Y__

#include <byte_file.y>
#include <buffered_file.y>
#include <byte_cursor.y>
#include <checksum.y>

#define EVENT_LOG_BAD -1
#define EVENT_LOG_SHORT -2
#define EVENT_LOG_MAX_PAYLOAD 512

class EventLogWriter{
    BufferedAtomicWriter file;
    BinaryBuffer record;
    Crc32 crc;
    int active;

    void init(){
        file.init();crc.init();active=0;
    }

    int begin(int path[1024],int count){
        if(active!=0 || file.begin(path,count)!=0){return EVENT_LOG_BAD;}
        int header[4];header[0]=89;header[1]=69;header[2]=76;header[3]=1;
        if(file.write(header,4)!=4){this.abort();return EVENT_LOG_BAD;}
        active=1;
        return 0;
    }

    // Each event has a timestamp, type, payload size, payload and CRC32.
    int write(int millis,int kind,int payload[512],int count){
        if(active!=1 || kind<0 || kind>255 || count<0 || count>EVENT_LOG_MAX_PAYLOAD){return EVENT_LOG_BAD;}
        record.init();
        record.write_int(millis,8,BYTE_ORDER_BIG);
        record.write_int(kind,1,BYTE_ORDER_BIG);
        record.write_varint(count);
        if(record.append(payload,count)!=count){return EVENT_LOG_BAD;}
        crc.reset();
        if(crc.update(record.storage,record.size())<0){return EVENT_LOG_BAD;}
        record.write_int(crc.digest(),4,BYTE_ORDER_BIG);
        if(file.write(record.storage,record.size())!=record.size()){active=2;return EVENT_LOG_BAD;}
        return count;
    }

    int commit(){
        if(active==0){return EVENT_LOG_BAD;}
        active=2;
        if(file.commit()!=0){return EVENT_LOG_BAD;}
        active=0;
        return 0;
    }

    int abort(){
        int status;status=file.abort();
        if(status==0){active=0;}
        return status;
    }
};

class EventLogReader{
    BufferedFileReader file;
    Crc32 crc;
    int bytes[528];
    int ready;
    int pending;
    int failed;
    int when;
    int category;
    int length;
    int offset;

    void init(){
        file.init();crc.init();ready=0;pending=0;failed=0;
    }

    int open(int path[1024],int count){
        if(ready!=0 || file.open(path,count)!=0){return EVENT_LOG_BAD;}
        if(file.read(bytes,4)!=4 || bytes[0]!=89 || bytes[1]!=69 || bytes[2]!=76 || bytes[3]!=1){
            file.close();return EVENT_LOG_BAD;
        }
        ready=1;pending=0;failed=0;
        return 0;
    }

    int read_record(){
        int status;status=file.read(bytes,9);
        if(status==0){return 0;}
        if(status!=9){return EVENT_LOG_BAD;}
        int first;first=file.get();
        if(first<0){return EVENT_LOG_BAD;}
        bytes[9]=first;
        int used;used=10;
        int second;
        if(first>=128){
            second=file.get();
            if(second<1 || second>4){return EVENT_LOG_BAD;}
            bytes[10]=second;used=11;
        }
        ByteCursor cursor;int value[1];
        if(cursor.init(bytes,used)!=0 || cursor.take(8,BYTE_ORDER_BIG,value)!=1){return EVENT_LOG_BAD;}
        when=value[0];
        if(cursor.take(1,BYTE_ORDER_BIG,value)!=1){return EVENT_LOG_BAD;}
        category=value[0];
        if(cursor.take_varint(value)!=1 || value[0]>EVENT_LOG_MAX_PAYLOAD){return EVENT_LOG_BAD;}
        length=value[0];offset=used;
        if(file.read(&bytes[used],length+4)!=length+4){return EVENT_LOG_BAD;}
        used+=length;
        if(cursor.init(&bytes[used],4)!=0 || cursor.take(4,BYTE_ORDER_BIG,value)!=1){return EVENT_LOG_BAD;}
        crc.reset();
        if(crc.update(bytes,used)!=used || crc.digest()!=value[0]){return EVENT_LOG_BAD;}
        pending=1;
        return 1;
    }

    // Success returns 1 and fills [unix milliseconds, type, payload length].
    // A short destination retains the next event and changes no output cells.
    int next(int payload[512],int capacity,int info[3]){
        if(ready==0 || failed!=0 || capacity<0 || capacity>100000){return EVENT_LOG_BAD;}
        int base;int metadata;
        base=&payload[0];metadata=&info[0];
        if(base<0 || base>100000-capacity || metadata<0 || metadata>99997 ||
           (capacity>0 && metadata<base+capacity && base<metadata+3)){return EVENT_LOG_BAD;}
        if(pending==0){
            int status;status=this.read_record();
            if(status<0){failed=1;}
            if(status<=0){return status;}
        }
        if(capacity<length){return EVENT_LOG_SHORT;}
        int i;
        for(i=0;i<length;i++){payload[i]=bytes[offset+i];}
        info[0]=when;info[1]=category;info[2]=length;
        pending=0;
        return 1;
    }

    int close(){
        if(ready==0){return EVENT_LOG_BAD;}
        int status;status=file.close();
        ready=0;pending=0;failed=0;
        return status;
    }
};

#endif
