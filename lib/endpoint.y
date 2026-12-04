#ifndef __ENDPOINT_Y__
#define __ENDPOINT_Y__

#include <memory.y>
#include <string.y>

class SocketEndpoint{
    int host[254];
    int host_count;
    int port_value;
    int brackets;

    void init(){
        host_count=0;
        port_value=-1;
        brackets=0;
    }

    // Parse a host and decimal port. The socket API validates the address at connection time.
    int parse(int text[260],int count){
        int base;
        base=&text[0];
        if(count<3 || count>260 || base<0 || base>100000-count){
            return -1;
        }

        int first;
        int delimiter;
        int use_brackets;
        first=0;
        delimiter=58;
        use_brackets=0;
        if(text[0]==91){
            first=1;
            delimiter=93;
            use_brackets=1;
        }

        int end;
        end=first;
        while(end<count && text[end]!=delimiter){
            end++;
        }
        if(end==first || end>=count-1){
            return -1;
        }
        int port_start;
        port_start=end+1;
        if(use_brackets==1){
            if(text[port_start]!=58 || port_start+1>=count || end-first>45){
                return -1;
            }
            port_start++;
        }else{
            if(end>253){return -1;}
        }

        int upper_end;
        int lower_end;
        upper_end=90;
        lower_end=122;
        if(use_brackets==1){
            upper_end=70;
            lower_end=102;
        }

        int i;
        int point;
        int saw_colon;
        saw_colon=0;
        for(i=first;i<end;i++){
            point=text[i];
            if((point>=48 && point<=57) || (point>=65 && point<=upper_end) ||
               (point>=97 && point<=lower_end) || point==46){
                continue;
            }
            if(use_brackets==1 && point==58){
                saw_colon=1;
                continue;
            }
            if(use_brackets==0 && point==45){
                continue;
            }
            return -1;
        }
        if(use_brackets==1 && saw_colon==0){return -1;}

        int port;
        port=0;
        for(i=port_start;i<count;i++){
            point=text[i];
            if(point<48 || point>57){return -1;}
            port=port*10+point-48;
            if(port>65535){return -1;}
        }

        if(array_move(host,&text[first],end-first)!=end-first){
            return -1;
        }
        host_count=end-first;
        host[host_count]=0;
        brackets=use_brackets;
        port_value=port;
        return 0;
    }

    int port(){
        return port_value;
    }

    int copy_host(int output[254],int capacity){
        if(port_value<0){return -1;}
        if(capacity<=host_count){return -2;}
        if(array_move(output,host,host_count+1)!=host_count+1){return -1;}
        return host_count;
    }

    int format(int output[262],int capacity){
        if(port_value<0){return -1;}
        int digits[6];
        int count;
        count=int_to_str_checked(port_value,digits,6);
        int required;
        required=host_count+1+2*brackets+count;
        if(capacity<=required){return -2;}
        int base;
        base=&output[0];
        if(base<0 || base>100000-required-1){return -1;}

        if(array_move(&output[brackets],host,host_count)!=host_count){return -1;}
        int at;
        at=host_count+brackets;
        if(brackets==1){
            output[0]=91;
            output[at]=93;
            at++;
        }
        output[at]=58;
        if(array_move(&output[at+1],digits,count+1)!=count+1){return -1;}
        return required;
    }
};

#endif
