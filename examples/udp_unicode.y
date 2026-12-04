#include <udp.y>
#include <binary.y>
#include <stdio.y>
#include <process.y>

UdpSocket sender;sender.init();
UdpSocket receiver;receiver.init();
int loopback[46]="127.0.0.1";
if(sender.bind(loopback,9,0)!=0 || receiver.bind(loopback,9,0)!=0){exit_process(1);}
if(receiver.set_read_timeout(1000)!=0){exit_process(1);}

int message[8]="网络🙂";
int length;length=utf8_encoded_size(message,3);
BinaryBuffer packet;packet.init();
if(packet.write_int(1,1,BYTE_ORDER_BIG)!=1 ||
   packet.write_int(length,2,BYTE_ORDER_BIG)!=1 ||
   packet.write_utf8(message,3)!=length){exit_process(1);}
int bytes[1024];int count;count=packet.copy_to(bytes,1024);
if(sender.send_to(bytes,count,loopback,9,receiver.local_port())!=count){exit_process(1);}

int address[46];int port[1];
count=receiver.receive_from(bytes,1024,address,46,port);
if(count<3 || port[0]!=sender.local_port()){exit_process(1);}
sender.close();receiver.close();

int format[1];int payload[1];int text[1024];int points;
if(packet.assign(bytes,count)!=count ||
   packet.read_int(1,BYTE_ORDER_BIG,format)!=1 || format[0]!=1 ||
   packet.read_int(2,BYTE_ORDER_BIG,payload)!=1 ||
   payload[0]!=packet.remaining()){exit_process(1);}
points=packet.read_utf8(payload[0],text,1024);
if(points<0){exit_process(1);}
print_str(text,points);out(10);
