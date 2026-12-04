#ifndef __NET_Y__
#define __NET_Y__

#include <system.y>

int tcp_listen(int address[46], int length, int port){
    asm("SYS 32\n");
    return EAX;
}

int tcp_connect(int address[46], int length, int port){
    asm("SYS 33\n");
    return EAX;
}

int tcp_accept(int handle){
    asm("SYS 34\n");
    return EAX;
}

int tcp_receive(int handle, int data[256], int count){
    asm("SYS 35\n");
    return EAX;
}

int tcp_send(int handle, int data[256], int count){
    asm("SYS 36\n");
    return EAX;
}

int tcp_close(int handle){
    asm("SYS 37\n");
    return EAX;
}

int tcp_local_port(int handle){
    asm("SYS 38\n");
    return EAX;
}

int tcp_set_read_timeout(int handle, int milliseconds){
    asm("SYS 39\n");
    return EAX;
}

int tcp_connect_host(int name[254], int length, int port){
    asm("SYS 40\n");
    return EAX;
}

int tcp_shutdown_write(int handle){
    asm("SYS 41\n");
    return EAX;
}

int tcp_set_write_timeout(int handle, int milliseconds){
    asm("SYS 42\n");
    return EAX;
}

int tcp_peer_endpoint(int handle, int address[46], int capacity, int port[1]){
    asm("SYS 43\n");
    return EAX;
}

int tcp_local_endpoint(int handle, int address[46], int capacity, int port[1]){
    asm("SYS 44\n");
    return EAX;
}

int tcp_receive_for(int handle, int data[256], int count, int milliseconds){
    asm("SYS 100\n");
    return EAX;
}

int tcp_connect_for(int address[46], int length, int port, int milliseconds){
    asm("SYS 107\n");
    return EAX;
}

#define NET_READ 1
#define NET_WRITE 2

// Wait for a set of sockets owned by the current thread. A zero interest
// disables a slot. Returns the number of ready slots, or -1 on error.
int net_wait(int handles[64],int interests[64],int events[64],int count,int milliseconds){
    asm("SYS 119\n");
    return EAX;
}

int tcp_set_nonblocking(int handle,int enabled){
    asm("SYS 122\n");
    return EAX;
}

class TcpStream{
    int handle;

    void init(){
        handle=0;
    }

    int connect(int address[46], int length, int port){
        if(handle>0){return 0-1;}
        handle=tcp_connect(address,length,port);
        if(handle<0){handle=0;return 0-1;}
        return 0;
    }

    // Connect to a numeric endpoint. Return -2 if the timeout expires.
    int connect_for(int address[46],int length,int port,int milliseconds){
        if(handle>0){return -1;}
        int connected;connected=tcp_connect_for(address,length,port,milliseconds);
        if(connected<0){return connected;}
        handle=connected;
        return 0;
    }

    int adopt(int accepted){
        if(handle>0 || accepted<=0){return 0-1;}
        handle=accepted;
        return 0;
    }

    // Hand off the handle to another stream object on this thread.
    int release(){
        if(handle<=0){return -1;}
        int current;current=handle;
        handle=0;
        return current;
    }

    int connect_host(int name[254], int length, int port){
        if(handle>0){return 0-1;}
        return this.adopt(tcp_connect_host(name,length,port));
    }

    int receive(int data[256], int count){
        return tcp_receive(handle,data,count);
    }

    int set_nonblocking(int enabled){
        return tcp_set_nonblocking(handle,enabled);
    }

    // Return 1 for completion, 0 for EOF, -2 on timeout, or -1 on error.
    // Report the number of bytes copied even when the read stops early.
    int read_exact(int data[256], int count, int received[1]){
        int copied;copied=0;
        int part;
        if(count<=0){
            part=this.receive(data,count);
            received[0]=0;
            if(part<0){return part;}
            return 1;
        }
        while(copied<count){
            part=tcp_receive(handle,&data[copied],count-copied);
            if(part<=0){
                received[0]=copied;
                return part;
            }
            copied=copied+part;
        }
        received[0]=copied;
        return 1;
    }

    // A per-call timeout overrides the stream default. Zero polls immediately.
    int receive_for(int data[256], int count, int milliseconds){
        return tcp_receive_for(handle,data,count,milliseconds);
    }

    // One monotonic budget covers the whole read, including partial transfers.
    int read_exact_for(int data[256], int count, int milliseconds, int received[1]){
        received[0]=0;
        if(milliseconds<0 || milliseconds>2147483647 || count>100000){return -1;}
        if(count>0){
            int base;base=&data[0];
            if(base<0 || base>100000-count){return -1;}
        }
        int part;
        if(count<=0){
            part=this.receive_for(data,count,milliseconds);
            if(part<0){return part;}
            return 1;
        }

        int start;start=monotonic_millis();
        int copied;copied=0;
        int remaining;
        while(copied<count){
            remaining=milliseconds-(monotonic_millis()-start);
            if(remaining<=0){
                if(milliseconds!=0){return -2;}
                remaining=0;
            }
            part=tcp_receive_for(handle,&data[copied],count-copied,remaining);
            if(part<=0){return part;}
            copied+=part;
            received[0]=copied;
        }
        return 1;
    }

    int send(int data[256], int count){
        return tcp_send(handle,data,count);
    }

    // Complete a write across partial sends. Return -2 on a write timeout.
    // On an error, the peer may have received a prefix.
    int send_all(int data[256], int count){
        if(count<=0){return this.send(data,count);}
        int base;base=&data[0];
        if(count>100000 || base<0 || base>100000-count){return -1;}
        int sent;sent=0;
        int chunk;
        int written;
        while(sent<count){
            chunk=count-sent;
            if(chunk>2048){chunk=2048;}
            written=tcp_send(handle,&data[sent],chunk);
            if(written<0){return written;}
            if(written==0){return -1;}
            sent=sent+written;
        }
        return sent;
    }

    int shutdown_write(){
        return tcp_shutdown_write(handle);
    }

    int set_read_timeout(int milliseconds){
        return tcp_set_read_timeout(handle,milliseconds);
    }

    int set_write_timeout(int milliseconds){
        return tcp_set_write_timeout(handle,milliseconds);
    }

    int peer_endpoint(int address[46], int capacity, int port[1]){
        return tcp_peer_endpoint(handle,address,capacity,port);
    }

    int local_endpoint(int address[46], int capacity, int port[1]){
        return tcp_local_endpoint(handle,address,capacity,port);
    }

    int close(){
        int status;
        status=tcp_close(handle);
        handle=0;
        return status;
    }
};

class TcpListener{
    int handle;

    void init(){
        handle=0;
    }

    int listen(int address[46], int length, int port){
        if(handle>0){return 0-1;}
        handle=tcp_listen(address,length,port);
        if(handle<0){handle=0;return 0-1;}
        return 0;
    }

    int local_port(){
        return tcp_local_port(handle);
    }

    int accept(){
        return tcp_accept(handle);
    }

    int set_accept_timeout(int milliseconds){
        return tcp_set_read_timeout(handle,milliseconds);
    }

    int local_endpoint(int address[46], int capacity, int port[1]){
        return tcp_local_endpoint(handle,address,capacity,port);
    }

    int close(){
        int status;
        status=tcp_close(handle);
        handle=0;
        return status;
    }
};

#endif
