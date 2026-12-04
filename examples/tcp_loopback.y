#include <net.y>
#include <process.y>

int address[16]="127.0.0.1";
TcpListener listener;
TcpStream client;
TcpStream peer;
listener.init();
client.init();
peer.init();

if(listener.listen(address,9,0)!=0){exit_process(1);}
int port;
port=listener.local_port();
if(client.connect(address,9,port)!=0){exit_process(1);}
int accepted;
accepted=listener.accept();
if(peer.adopt(accepted)!=0){exit_process(1);}
listener.close();

int data[1];
data[0]=65;
if(client.send(data,1)!=1){exit_process(1);}
if(peer.receive(data,1)!=1){exit_process(1);}
out(data[0]);
out(10);
client.close();
peer.close();
