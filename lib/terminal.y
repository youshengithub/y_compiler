#ifndef __TERMINAL_Y__
#define __TERMINAL_Y__

#include <stdio.y>

class Terminal{
    int output;

    int init(int stream){
        if(stream!=STREAM_STDOUT && stream!=STREAM_STDERR){return -1;}
        output=stream;
        return 0;
    }

    int input_is_terminal(){
        return is_terminal(STREAM_STDIN);
    }

    int output_is_terminal(){
        return is_terminal(output);
    }

    void write(int text[256], int length){
        if(output==STREAM_STDERR){
            print_error(text,length);
        }else{
            print_str(text,length);
        }
    }

    void write_char(int point){
        if(output==STREAM_STDERR){
            print_error_char(point);
        }else{
            print_char(point);
        }
    }

    void write_int(int value){
        if(output==STREAM_STDERR){
            print_error_int(value);
        }else{
            print_int(value);
        }
    }

    void write_line(int text[256], int length){
        this.write(text,length);
        this.write_char(10);
    }

    void flush(){
        if(output==STREAM_STDOUT){flush_stdout();}
    }

    int read_char(){
        return read_char();
    }

    int try_read_int(int value[1]){
        return try_read_int(value);
    }

    int try_read_line(int text[256], int capacity, int size[1]){
        return try_read_line(text,capacity,size);
    }
};

#endif
