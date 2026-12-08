#ifndef __FILE_Y__
#define __FILE_Y__

#define FILE_READ 0
#define FILE_WRITE 1
#define FILE_APPEND 2
#define FILE_UPDATE 3
#define FILE_REPLACE 4
#define FILE_CREATE_NEW 5
#define FILE_READ_REGULAR 6
#define SEEK_START 0
#define SEEK_CURRENT 1
#define SEEK_END 2

int file_open(int path[256], int length, int mode){
    asm("HOST file_open\n");
    return EAX;
}

int file_read(int handle, int data[256], int count){
    asm("HOST file_read\n");
    return EAX;
}

int file_write(int handle, int data[256], int count){
    asm("HOST file_write\n");
    return EAX;
}

int file_close(int handle){
    asm("HOST file_close\n");
    return EAX;
}

int file_flush(int handle){
    asm("HOST file_flush\n");
    return EAX;
}

int file_sync(int handle){
    asm("HOST file_sync\n");
    return EAX;
}

int file_seek(int handle, int offset, int origin){
    asm("HOST file_seek\n");
    return EAX;
}

int file_write_text(int handle, int points[256], int count){
    asm("HOST file_write_text\n");
    return EAX;
}

int file_read_char(int handle){
    asm("HOST file_read_char\n");
    return EAX;
}

#define PATH_MISSING 0
#define PATH_FILE 1
#define PATH_DIRECTORY 2
#define PATH_OTHER 3

int file_path_kind(int path[256], int length){
    asm("HOST file_path_kind\n");
    return EAX;
}

int file_read_line(int handle, int text[256], int capacity, int size[1]){
    asm("HOST file_read_line\n");
    return EAX;
}

int file_remove_path(int path[4096], int length){
    asm("HOST file_remove_path\n");
    return EAX;
}

int file_replace_path(int source[4096], int source_length, int destination[4096], int destination_length){
    asm("HOST file_replace_path\n");
    return EAX;
}

int file_info(int path[4096], int length, int result[3]){
    asm("HOST file_info\n");
    return EAX;
}

class FileInfo{
    int fields[3];

    void init(){
        fields[0]=0;
        fields[1]=0;
        fields[2]=0;
    }

    int read_path(int path[4096], int length){
        return file_info(path,length,fields);
    }

    int kind(){
        return fields[0];
    }

    int size(){
        return fields[1];
    }

    int modified_millis(){
        return fields[2];
    }
};

class File{
    int handle;

    void init(){
        handle=0;
    }

    int open(int path[256], int length, int mode){
        if(handle>0){return 0-1;}
        handle=file_open(path,length,mode);
        if(handle<0){
            handle=0;
            return 0-1;
        }
        return 0;
    }

    int read(int data[256], int count){
        return file_read(handle,data,count);
    }

    int write(int data[256], int count){
        return file_write(handle,data,count);
    }

    int write_text(int text[256], int count){
        return file_write_text(handle,text,count);
    }

    int read_char(){
        return file_read_char(handle);
    }

    // Read UTF-8 through LF and remove a preceding CR. On truncation,
    // consume the rest of the line so the next read starts after LF.
    int try_read_line(int text[256], int capacity, int size[1]){
        return file_read_line(handle,text,capacity,size);
    }

    int seek(int offset, int origin){
        return file_seek(handle,offset,origin);
    }

    int tell(){
        return file_seek(handle,0,SEEK_CURRENT);
    }

    int size(){
        int original;
        original=this.tell();
        if(original<0){return 0-1;}
        int end;
        end=file_seek(handle,0,SEEK_END);
        if(file_seek(handle,original,SEEK_START)<0){return 0-1;}
        return end;
    }

    int flush(){
        return file_flush(handle);
    }

    // Flush an open writable file and request storage synchronization.
    int sync(){
        return file_sync(handle);
    }

    int remove_path(int path[4096], int length){
        return file_remove_path(path,length);
    }

    int replace_path(int source[4096], int source_length, int destination[4096], int destination_length){
        return file_replace_path(source,source_length,destination,destination_length);
    }

    int close(){
        int status;
        status=file_close(handle);
        handle=0;
        return status;
    }
};

int directory_open(int path[256], int length){
    asm("HOST directory_open\n");
    return EAX;
}

int directory_read(int handle, int name[256], int capacity, int kind[1]){
    asm("HOST directory_read\n");
    return EAX;
}

int directory_close(int handle){
    asm("HOST directory_close\n");
    return EAX;
}

int directory_create(int path[256], int length){
    asm("HOST directory_create\n");
    return EAX;
}

int directory_remove(int path[256], int length){
    asm("HOST directory_remove\n");
    return EAX;
}

class Directory{
    int handle;

    void init(){
        handle=0;
    }

    int open(int path[256], int length){
        if(handle>0){return -1;}
        handle=directory_open(path,length);
        if(handle<=0){return -1;}
        return 0;
    }

    // A positive length is the number of Unicode code points.
    // A short buffer returns -2 without consuming the pending entry.
    int read(int name[256], int capacity, int kind[1]){
        return directory_read(handle,name,capacity,kind);
    }

    int close(){
        int status;status=directory_close(handle);
        handle=0;
        return status;
    }

    int create(int path[256], int length){
        return directory_create(path,length);
    }

    int remove_empty(int path[256], int length){
        return directory_remove(path,length);
    }
};

#endif
