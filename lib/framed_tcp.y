#ifndef __FRAMED_TCP_Y__
#define __FRAMED_TCP_Y__

#include <net.y>
#include <memory.y>
#include <byte_buffer.y>

#define FRAME_TIMEOUT -2
#define FRAME_SHORT_BUFFER -3
#define FRAME_BAD_STREAM -4
#define FRAME_MAX_PAYLOAD 4096

int frame_payload_size(int header[4]){
    return header[0]*16777216+header[1]*65536+header[2]*256+header[3];
}

// Poll into caller-owned storage containing the header followed by the payload.
// Set filled[0] to zero for each new frame and keep the packet for partial reads.
int frame_poll_packet(int socket,int packet[4100],int capacity,int filled[1]){
    if(capacity<0 || capacity>FRAME_MAX_PAYLOAD || filled[0]<0 || filled[0]>capacity+4){return -1;}
    int part;
    while(filled[0]<4){
        part=tcp_receive_for(socket,&packet[filled[0]],4-filled[0],0);
        if(part<0){return part;}
        if(part==0){
            if(filled[0]==0){return 0;}
            return FRAME_BAD_STREAM;
        }
        filled[0]+=part;
    }
    int limit;limit=frame_payload_size(packet)+4;
    if(limit>capacity+4 || filled[0]>limit){return FRAME_BAD_STREAM;}
    while(filled[0]<limit){
        part=tcp_receive_for(socket,&packet[filled[0]],limit-filled[0],0);
        if(part<0){return part;}
        if(part==0){return FRAME_BAD_STREAM;}
        filled[0]+=part;
    }
    return 1;
}

class FramedTcpStream{
    TcpStream stream;
    int header[4];
    int header_count;
    ByteBuffer payload;
    int payload_count;
    int incoming_length;
    int incoming_failed;
    ByteBuffer outgoing;
    int sent;
    int queued;

    void reset_read(){
        header_count=0;
        payload_count=0;
        incoming_length=-1;
        if(payload.handle!=0){payload.resize(0);}
    }

    void init(){
        stream.init();
        payload.init();
        outgoing.init();
        this.reset_read();
        incoming_failed=0;
        sent=0;
        queued=0;
    }

    int connect(int address[46], int length, int port){
        return stream.connect(address,length,port);
    }

    int connect_for(int address[46],int length,int port,int milliseconds){
        return stream.connect_for(address,length,port,milliseconds);
    }

    int connect_host(int name[254], int length, int port){
        return stream.connect_host(name,length,port);
    }

    int adopt(int accepted){
        return stream.adopt(accepted);
    }

    int set_read_timeout(int milliseconds){
        return stream.set_read_timeout(milliseconds);
    }

    int set_write_timeout(int milliseconds){
        return stream.set_write_timeout(milliseconds);
    }

    int prepare_header(int count){
        if(queued!=0 || count<0 || count>FRAME_MAX_PAYLOAD){return -1;}
        if(outgoing.handle==0 && outgoing.open(FRAME_MAX_PAYLOAD+4)!=0){return -1;}
        if(outgoing.resize(0)!=0){return -1;}
        int length[4];length[2]=count/256;length[3]=count%256;
        if(outgoing.append(length,4)!=4){return -1;}
        return 0;
    }

    // Queue one frame. The header is an unsigned 32-bit big-endian byte length.
    int prepare_frame(int data[4096], int count){
        if(this.prepare_header(count)!=0 ||
           (count>0 && outgoing.append(data,count)!=count)){return -1;}
        sent=0;
        queued=4+count;
        return 0;
    }

    int prepare_buffer(int source,int offset,int count){
        if(source==outgoing.handle || this.prepare_header(count)!=0 ||
           (count>0 && outgoing.append_buffer(source,offset,count)!=count)){return -1;}
        sent=0;
        queued=4+count;
        return 0;
    }

    // A timeout preserves the remaining bytes for another flush.
    int flush_frame(){
        if(queued==0){return 0;}
        int written;
        while(sent<queued){
            written=outgoing.send_socket(stream.handle,sent,queued-sent);
            if(written<0){return written;}
            if(written==0){return -1;}
            sent+=written;
        }
        sent=0;
        queued=0;
        return 1;
    }

    int send_frame(int data[4096], int count){
        if(this.prepare_frame(data,count)!=0){return -1;}
        return this.flush_frame();
    }

    int receive_part(int output[4096], int count, int deadline){
        if(deadline<0){return stream.receive(output,count);}
        if(deadline==0){return stream.receive_for(output,count,0);}
        int remaining;remaining=deadline-monotonic_millis();
        if(remaining<=0){return FRAME_TIMEOUT;}
        return stream.receive_for(output,count,remaining);
    }

    int read_header_until(int deadline){
        int part;
        while(header_count<4){
            part=this.receive_part(&header[header_count],4-header_count,deadline);
            if(part<0){return part;}
            if(part==0){
                if(header_count==0){return 0;}
                incoming_failed=1;
                return FRAME_BAD_STREAM;
            }
            header_count+=part;
        }
        incoming_length=frame_payload_size(header);
        if(incoming_length>FRAME_MAX_PAYLOAD){
            incoming_failed=1;
            return FRAME_BAD_STREAM;
        }
        return 1;
    }

    int read_header(){
        return this.read_header_until(-1);
    }

    int read_body_until(int deadline){
        if(incoming_failed!=0){return FRAME_BAD_STREAM;}
        int part;
        if(incoming_length<0){
            part=this.read_header_until(deadline);
            if(part!=1){return part;}
        }
        if(incoming_length>0 && payload.handle==0 && payload.open(FRAME_MAX_PAYLOAD)!=0){return -1;}
        while(payload_count<incoming_length){
            int budget;budget=-1;
            if(deadline>=0){budget=deadline;}
            if(deadline>0){
                budget=deadline-monotonic_millis();
                if(budget<=0){return FRAME_TIMEOUT;}
            }
            part=payload.append_socket(stream.handle,incoming_length-payload_count,budget);
            if(part<0){return part;}
            if(part==0){incoming_failed=1;return FRAME_BAD_STREAM;}
            payload_count+=part;
        }
        return 1;
    }

    int receive_frame_until(int output[4096], int capacity, int size[1], int deadline){
        if(capacity<0 || capacity>100000){return -1;}
        int base;int count_address;
        base=&output[0];count_address=&size[0];
        if(count_address>=base && count_address<base+capacity){return -1;}
        int status;status=this.read_body_until(deadline);
        if(status!=1){return status;}
        if(capacity<incoming_length){return FRAME_SHORT_BUFFER;}
        if(incoming_length>0 && payload.read(0,output,incoming_length)!=incoming_length){return -1;}
        size[0]=incoming_length;
        this.reset_read();
        return 1;
    }

    int receive_buffer_until(int target,int capacity,int size[1],int deadline){
        if(capacity<0 || capacity>FRAME_MAX_PAYLOAD || target==payload.handle ||
           byte_buffer_call(3,target,0,0,0)<0){return -1;}
        int status;status=this.read_body_until(deadline);
        if(status!=1){return status;}
        if(capacity<incoming_length){return FRAME_SHORT_BUFFER;}
        if(incoming_length>0 &&
           byte_buffer_call(9,target,0,payload.handle,incoming_length)!=incoming_length){return -1;}
        size[0]=incoming_length;
        this.reset_read();
        return 1;
    }

    // Return 1 for a frame, 0 for EOF, or a negative status. Short buffers
    // retain a complete frame. A timeout retains any partial frame state.
    int receive_frame(int output[4096], int capacity, int size[1]){
        return this.receive_frame_until(output,capacity,size,-1);
    }

    // The total budget covers both header and payload. Zero polls for available data.
    int receive_frame_for(int output[4096], int capacity, int size[1], int milliseconds){
        if(milliseconds<0 || milliseconds>2147483647){return -1;}
        int deadline;deadline=0;
        if(milliseconds>0){deadline=monotonic_millis()+milliseconds;}
        return this.receive_frame_until(output,capacity,size,deadline);
    }

    void clear_buffers(){
        if(payload.handle!=0){payload.close();}
        if(outgoing.handle!=0){outgoing.close();}
        this.reset_read();
        incoming_failed=0;
        sent=0;
        queued=0;
    }

    // Transfer the socket only between frames, releasing both work buffers.
    int release(){
        if(queued!=0 || header_count!=0 || incoming_failed!=0){return -1;}
        int handle;handle=stream.release();
        if(handle>0){this.clear_buffers();}
        return handle;
    }

    int close(){
        int status;status=stream.close();
        this.clear_buffers();
        return status;
    }
};

#endif
