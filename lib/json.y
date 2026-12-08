#ifndef __JSON_Y__
#define __JSON_Y__

#include <decimal.y>
#include <real.y>
#include <utf8_file.y>

#define JSON_ERROR -1
#define JSON_SHORT_BUFFER -2
#define JSON_END 0
#define JSON_OBJECT 1
#define JSON_OBJECT_END 2
#define JSON_ARRAY 3
#define JSON_ARRAY_END 4
#define JSON_KEY 5
#define JSON_STRING 6
#define JSON_NUMBER 7
#define JSON_TRUE 8
#define JSON_FALSE 9
#define JSON_NULL 10
#define JSON_TOKEN_LIMIT 4096

#define JSON_OBJECT_FIRST 11
#define JSON_OBJECT_KEY 12
#define JSON_OBJECT_VALUE 13
#define JSON_OBJECT_AFTER 14
#define JSON_ARRAY_FIRST 15
#define JSON_ARRAY_VALUE 16
#define JSON_ARRAY_AFTER 17

int json_space(int point){
    if(point==32 || point==9 || point==10 || point==13){return 1;}
    return 0;
}

int json_hex(int point){
    if(point>=48 && point<=57){return point-48;}
    if(point>=65 && point<=70){return point-55;}
    if(point>=97 && point<=102){return point-87;}
    return -1;
}

class JsonReader{
    int input[4096];
    int token[JSON_TOKEN_LIMIT];
    int frames[64];
    int input_length;
    int token_length;
    int position;
    int depth;
    int root_seen;
    int current;
    int failure;
    private Utf8FileReader file;
    private bool file_mode;
    private bool have_lookahead;
    private int lookahead;

    private void reset_input(){
        input_length=0;
        token_length=0;
        position=0;
        depth=0;
        root_seen=0;
        failure=-1;
        current=JSON_END;
        have_lookahead=false;
        lookahead=UTF8_FILE_EOF;
    }

    int init(const int text[], int count){
        if(file_mode){return JSON_ERROR;}
        this.reset_input();
        if(count<0 || count>len(text) || count>len(input)){current=this.fail();return current;}
        int i;
        for(i=0;i<count;i++){input[i]=text[i];}
        input_length=count;
        return 0;
    }

    int init(text document){
        if(file_mode){return JSON_ERROR;}
        this.reset_input();
        int count=len(document);
        if(count>len(input)){current=this.fail();return current;}
        for(auto index,auto point in document){input[index]=point;}
        input_length=count;
        return 0;
    }

    int open_file(int path[],int count){
        if(file_mode || count<0 || count>len(path) || file.open(path,count)!=0){return JSON_ERROR;}
        this.reset_input();
        file_mode=true;
        return 0;
    }

    int open_file(text path){
        int count=len(path);
        if(count==0 || count>4096){return JSON_ERROR;}
        int location[4096];
        for(auto index,auto point in path){
            if(point==0){return JSON_ERROR;}
            location[index]=point;
        }
        return this.open_file(location,count);
    }

    int close(){
        if(!file_mode){return 0;}
        int status=file.close();
        file_mode=false;
        this.reset_input();
        return status;
    }

    int error_index(){
        return failure;
    }

    int input_error(){
        if(file_mode && failure>=0 && lookahead<UTF8_FILE_EOF){return lookahead;}
        return 0;
    }

    int peek(){
        if(file_mode){
            if(!have_lookahead){lookahead=file.read_char();have_lookahead=true;}
            return lookahead;
        }
        if(position>=input_length){return UTF8_FILE_EOF;}
        int point=input[position];
        if(point<0){return UTF8_FILE_INVALID;}
        return point;
    }

    private void consume(){
        position++;
        have_lookahead=false;
    }

    void skip_space(){
        while(json_space(this.peek())==1){this.consume();}
    }

    int fail(){
        failure=position;
        return JSON_ERROR;
    }

    private int append_token(int point){
        if(token_length>=JSON_TOKEN_LIMIT){return this.fail();}
        token[token_length]=point;
        token_length++;
        return 0;
    }

    int read_hex4(){
        int result;result=0;
        int i;int part;
        for(i=0;i<4;i++){
            part=json_hex(this.peek());
            if(part<0){return -1;}
            result=result*16+part;
            this.consume();
        }
        return result;
    }

    int read_escape(){
        int point;point=this.peek();
        if(point<0){return -1;}
        this.consume();
        if(point==34 || point==47 || point==92){return point;}
        if(point==98){return 8;}
        if(point==102){return 12;}
        if(point==110){return 10;}
        if(point==114){return 13;}
        if(point==116){return 9;}
        if(point!=117){return -1;}

        int first;first=this.read_hex4();
        if(first<0){return -1;}
        if(first>=56320 && first<=57343){return -1;}
        if(first<55296 || first>56319){return first;}
        if(this.peek()!=92){return -1;}
        this.consume();
        if(this.peek()!=117){return -1;}
        this.consume();
        int second;second=this.read_hex4();
        if(second<56320 || second>57343){return -1;}
        return 65536+(first-55296)*1024+second-56320;
    }

    int parse_string(int event){
        if(this.peek()!=34){return this.fail();}
        this.consume();
        int point=this.peek();
        while(point>=0){
            this.consume();
            if(point==34){return event;}
            if(point==92){
                point=this.read_escape();
                if(point<0){return this.fail();}
            }else{
                if(point<32 || point>1114111 || (point>=55296 && point<=57343)){
                    return this.fail();
                }
            }
            if(this.append_token(point)<0){return JSON_ERROR;}
            point=this.peek();
        }
        return this.fail();
    }

    int parse_digits(){
        int first=token_length;
        int point;point=this.peek();
        while(point>=48 && point<=57){
            if(this.append_token(point)<0){return JSON_ERROR;}
            this.consume();
            point=this.peek();
        }
        return token_length-first;
    }

    private int number_punctuation(){
        if(this.append_token(this.peek())<0){return JSON_ERROR;}
        this.consume();
        return 0;
    }

    int is_value_end(){
        int point;point=this.peek();
        if(point==-1 || point==44 || point==93 || point==125 || json_space(point)==1){return 1;}
        return 0;
    }

    int parse_number(){
        if(this.peek()==45 && this.number_punctuation()<0){return JSON_ERROR;}
        if(this.peek()==48){if(this.number_punctuation()<0){return JSON_ERROR;}}
        else{if(this.parse_digits()<=0){return this.fail();}}
        if(this.peek()==46){
            if(this.number_punctuation()<0){return JSON_ERROR;}
            if(this.parse_digits()<=0){return this.fail();}
        }
        int point;point=this.peek();
        if(point==101 || point==69){
            if(this.number_punctuation()<0){return JSON_ERROR;}
            point=this.peek();
            if((point==43 || point==45) && this.number_punctuation()<0){return JSON_ERROR;}
            if(this.parse_digits()<=0){return this.fail();}
        }
        if(this.is_value_end()==0){return this.fail();}
        return JSON_NUMBER;
    }

    int parse_literal(int text[8], int count, int event){
        int i;
        for(i=0;i<count;i++){
            if(this.peek()!=text[i]){return this.fail();}
            this.consume();
        }
        if(this.is_value_end()==0){return this.fail();}
        return event;
    }

    int parse_value(){
        int point;point=this.peek();
        if(point==123 || point==91){
            if(depth>=64){return this.fail();}
            this.consume();
            if(point==123){
                frames[depth]=JSON_OBJECT_FIRST;
                depth++;
                return JSON_OBJECT;
            }
            frames[depth]=JSON_ARRAY_FIRST;
            depth++;
            return JSON_ARRAY;
        }
        if(point==34){return this.parse_string(JSON_STRING);}
        if(point==45 || (point>=48 && point<=57)){return this.parse_number();}
        if(point==116){int true_text[8]="true";return this.parse_literal(true_text,4,JSON_TRUE);}
        if(point==102){int false_text[8]="false";return this.parse_literal(false_text,5,JSON_FALSE);}
        if(point==110){int null_text[8]="null";return this.parse_literal(null_text,4,JSON_NULL);}
        return this.fail();
    }

    int close_value(int event){
        this.consume();
        depth--;
        return event;
    }

    int advance(){
        if(failure>=0){return JSON_ERROR;}
        token_length=0;
        // Ignore one UTF-8 signature at the start of a file. Keep its position
        // in the original input so diagnostics still count every code point.
        if(file_mode && position==0 && this.peek()==0xfeff){this.consume();}
        this.skip_space();
        if(depth==0){
            if(root_seen==0){root_seen=1;return this.parse_value();}
            if(this.peek()==UTF8_FILE_EOF){return JSON_END;}
            return this.fail();
        }

        int frame;frame=depth-1;
        int mode;mode=frames[frame];
        int point;point=this.peek();
        if(mode==JSON_OBJECT_AFTER || mode==JSON_ARRAY_AFTER){
            if(mode==JSON_OBJECT_AFTER && point==125){return this.close_value(JSON_OBJECT_END);}
            if(mode==JSON_ARRAY_AFTER && point==93){return this.close_value(JSON_ARRAY_END);}
            if(point!=44){return this.fail();}
            this.consume();
            this.skip_space();
            point=this.peek();
            if(mode==JSON_OBJECT_AFTER){mode=JSON_OBJECT_KEY;}
            else{mode=JSON_ARRAY_VALUE;}
        }

        if(mode==JSON_OBJECT_FIRST && point==125){return this.close_value(JSON_OBJECT_END);}
        if(mode==JSON_ARRAY_FIRST && point==93){return this.close_value(JSON_ARRAY_END);}
        if(mode==JSON_OBJECT_FIRST || mode==JSON_OBJECT_KEY){
            frames[frame]=JSON_OBJECT_VALUE;
            return this.parse_string(JSON_KEY);
        }
        if(mode==JSON_OBJECT_VALUE){
            if(point!=58){return this.fail();}
            this.consume();
            this.skip_space();
            frames[frame]=JSON_OBJECT_AFTER;
            return this.parse_value();
        }
        frames[frame]=JSON_ARRAY_AFTER;
        return this.parse_value();
    }

    int next(){
        current=this.advance();
        return current;
    }

    bool text_equals(const int text[],int count){
        if(current!=JSON_KEY && current!=JSON_STRING && current!=JSON_NUMBER){return false;}
        if(count!=token_length || count>len(text)){return false;}
        for(int i=0;i<count;i++){
            if(text[i]!=token[i]){return false;}
        }
        return true;
    }

    bool text_equals(text value){
        if(current!=JSON_KEY && current!=JSON_STRING && current!=JSON_NUMBER){return false;}
        if(len(value)!=token_length){return false;}
        for(auto index,auto point in value){
            if(point!=token[index]){return false;}
        }
        return true;
    }

    int skip_value(){
        int event=current;
        if(event==JSON_KEY){event=this.next();}
        if(event>=JSON_STRING && event<=JSON_NULL){return event;}
        if(event!=JSON_OBJECT && event!=JSON_ARRAY){return JSON_ERROR;}
        int container_depth=depth;
        while(depth>=container_depth){
            event=this.next();
            if(event<=JSON_END){return JSON_ERROR;}
        }
        return event;
    }

    int copy_text(int text[], int capacity){
        if(current!=JSON_KEY && current!=JSON_STRING && current!=JSON_NUMBER){return JSON_ERROR;}
        if(capacity<0){return JSON_ERROR;}
        if(capacity<=token_length || len(text)<=token_length){return JSON_SHORT_BUFFER;}
        int i;
        for(i=0;i<token_length;i++){text[i]=token[i];}
        text[token_length]=0;
        return token_length;
    }

    int read_fixed(int scale, int result[1]){
        if(current!=JSON_NUMBER){return 0;}
        return parse_fixed(token,token_length,scale,result);
    }

    int read_i64(int result[1]){
        if(current!=JSON_NUMBER){return 0;}
        return parse_int(token,token_length,result);
    }

    int read_real(ref real result){
        if(current!=JSON_NUMBER){return 0;}
        return parse_real(token,token_length,&result);
    }

    int read_boolean(ref bool result){
        if(current==JSON_TRUE){result=true;return 1;}
        if(current==JSON_FALSE){result=false;return 1;}
        return 0;
    }
};

#endif
