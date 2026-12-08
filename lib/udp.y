#ifndef __UDP_Y__
#define __UDP_Y__

#include <net.y>

#define UDP_TIMEOUT -2
#define UDP_SHORT_BUFFER -3

int udp_bind(int address[46], int length, int port){
    asm("HOST udp_bind\n");
    return EAX;
}

int udp_send_to(int handle, int data[256], int count, int address[46], int length, int port){
    asm("HOST udp_send_to\n");
    return EAX;
}

int udp_receive_from(int handle, int data[256], int capacity, int address[46], int address_capacity, int port[1]){
    asm("HOST udp_receive_from\n");
    return EAX;
}

class UdpSocket{
    int handle;

    void init(){
        handle=0;
    }

    int bind(int address[46], int length, int port){
        if(handle>0){return -1;}
        handle=udp_bind(address,length,port);
        if(handle<0){handle=0;return -1;}
        return 0;
    }

    int send_to(int data[256], int count, int address[46], int length, int port){
        return udp_send_to(handle,data,count,address,length,port);
    }

    // A short output buffer drops this datagram and leaves all outputs untouched.
    int receive_from(int data[256], int capacity, int address[46], int address_capacity, int port[1]){
        return udp_receive_from(handle,data,capacity,address,address_capacity,port);
    }

    int local_port(){
        return tcp_local_port(handle);
    }

    int local_endpoint(int address[46], int capacity, int port[1]){
        return tcp_local_endpoint(handle,address,capacity,port);
    }

    int set_read_timeout(int milliseconds){
        return tcp_set_read_timeout(handle,milliseconds);
    }

    int set_write_timeout(int milliseconds){
        return tcp_set_write_timeout(handle,milliseconds);
    }

    int close(){
        int status;status=tcp_close(handle);
        handle=0;
        return status;
    }
};

#endif
