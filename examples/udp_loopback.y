#include <udp.y>
#include <stdio.y>
#include <process.y>

UdpSocket sender;sender.init();
UdpSocket receiver;receiver.init();
int loopback[46]="127.0.0.1";
if(sender.bind(loopback,9,0)!=0 || receiver.bind(loopback,9,0)!=0){exit_process(1);}
if(receiver.set_read_timeout(1000)!=0){exit_process(1);}

int message[16]="ping";
if(sender.send_to(message,4,loopback,9,receiver.local_port())!=4){exit_process(1);}
int data[16];int address[46];int port[1];int received;
received=receiver.receive_from(data,16,address,46,port);
if(received!=4 || port[0]!=sender.local_port()){exit_process(1);}
print_str(data,received);out(10);
sender.close();
receiver.close();
