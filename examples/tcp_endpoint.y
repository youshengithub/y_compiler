#include <endpoint.y>
#include <net.y>
#include <process.y>
#include <terminal.y>
#include <text_builder.y>

int loopback[16]="127.0.0.1";
int host_points;
host_points=9;
int option[4];
int use_ipv6;
use_ipv6=0;
if(read_arg(0,option,4)==1 && option[0]==54){
    loopback[0]=58;
    loopback[1]=58;
    loopback[2]=49;
    loopback[3]=0;
    host_points=3;
    use_ipv6=1;
}

TcpListener server;
server.init();
if(server.listen(loopback,host_points,0)!=0 || server.set_accept_timeout(1000)!=0){
    exit_process(1);
}

StringBuilder address;
address.init();
if(use_ipv6==1){address.append_char(91);}
address.append(loopback,host_points);
if(use_ipv6==1){address.append_char(93);}
address.append_char(58);
address.append_int(server.local_port());

int text[32];
int length;
length=address.copy_to(text,32);
SocketEndpoint endpoint;
endpoint.init();
if(length<0 || endpoint.parse(text,length)!=0){
    exit_process(2);
}

int host[46];
int host_length;
host_length=endpoint.copy_host(host,46);
TcpStream sender;
sender.init();
if(host_length<0 || sender.connect_for(host,host_length,endpoint.port(),1000)!=0){
    exit_process(3);
}

TcpStream receiver;
receiver.init();
if(receiver.adopt(server.accept())!=0 || receiver.set_read_timeout(1000)!=0){
    exit_process(4);
}
int payload[1];
payload[0]=42;
if(sender.send_all(payload,1)!=1 || sender.shutdown_write()!=0){
    exit_process(5);
}
if(receiver.receive(payload,1)!=1 || payload[0]!=42){
    exit_process(6);
}
if(receiver.close()!=0 || sender.close()!=0 || server.close()!=0){
    exit_process(7);
}

Terminal output;
output.init(STREAM_STDOUT);
output.write_int(payload[0]);
output.write_char(10);
