#ifndef __REMOTE_ADMIN_PROFILES_Y__
#define __REMOTE_ADMIN_PROFILES_Y__

#include "remote_admin_protocol.y"
#include <delimited_text.y>

class AdminProfiles{
    File source;
    int label[81];int label_length;
    int key_file[1024];int key_length;
    int port;
    int lines;

    int open(int path[1024],int length){
        source.init();lines=0;
        if(length<1){return -1;}
        return source.open(path,length,FILE_READ_REGULAR);
    }

    int parse_row(int line[1120],int length){
        TextSplitter fields;fields.init();
        int size[1];int port_text[6];
        if(fields.assign(line,length,9)!=0 || fields.next(label,81,size)!=PART_FOUND ||
           size[0]<1 || admin_safe_text(label,size[0],0)!=1){return -1;}
        label_length=size[0];
        if(fields.next(port_text,6,size)!=PART_FOUND){return -1;}
        port=admin_parse_port(port_text,size[0]);
        if(port<1 || fields.next(key_file,1024,size)!=PART_FOUND || size[0]<1){return -1;}
        key_length=size[0];
        int i;
        for(i=0;i<key_length;i++){if(admin_safe_text_point(key_file[i],0)!=1){return -1;}}
        int extra[1];
        if(fields.next(extra,1,size)!=PART_END){return -1;}
        return 1;
    }

    int next(){
        int line[1120];int length[1];int status;
        status=source.try_read_line(line,1120,length);
        while(status==1){
            lines++;
            if(lines>128){return -1;}
            if(length[0]>0 && line[0]!=35){return this.parse_row(line,length[0]);}
            status=source.try_read_line(line,1120,length);
        }
        if(status== -1){return 0;}
        return -1;
    }

    int close(){return source.close();}
};

int admin_find_profile(int file[1024],int file_length,int label[81],int length,
                       int endpoint[1],int key[1024],int key_size[1]){
    if(length<1 || length>80){return -1;}
    AdminProfiles profiles;
    if(profiles.open(file,file_length)!=0){return -1;}
    int matches;int status;matches=0;
    int found_port;int found_path[1024];int found_length;
    status=profiles.next();
    while(status==1){
        if(profiles.label_length==length && strcmp(profiles.label,label,length)==0){
            matches++;
            found_port=profiles.port;found_length=profiles.key_length;
            if(array_move(found_path,profiles.key_file,found_length+1)!=found_length+1){status=0-1;break;}
        }
        status=profiles.next();
    }
    if(profiles.close()!=0 || status<0 || matches!=1){return -1;}
    if(array_move(key,found_path,found_length+1)!=found_length+1){return -1;}
    endpoint[0]=found_port;key_size[0]=found_length;
    return 0;
}

#endif
