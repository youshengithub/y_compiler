#ifndef __JSON_Y__
#define __JSON_Y__

#include <decimal.y>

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
    int token[4096];
    int frames[64];
    int input_length;
    int token_length;
    int position;
    int depth;
    int root_seen;
    int current;
    int failure;

    int init(int text[4096], int count){
        input_length=0;
        token_length=0;
        position=0;
        depth=0;
        root_seen=0;
        failure=-1;
        current=JSON_END;
        if(count<0 || count>4096){failure=0;current=JSON_ERROR;return JSON_ERROR;}
        int i;
        for(i=0;i<count;i++){input[i]=text[i];}
        input_length=count;
        return 0;
    }

    int error_index(){
        return failure;
    }

    int peek(){
        if(position>=input_length){return -1;}
        return input[position];
    }

    void skip_space(){
        while(json_space(this.peek())==1){position++;}
    }

    int fail(){
        failure=position;
        return JSON_ERROR;
    }

    int read_hex4(){
        int result;result=0;
        int i;int part;
        for(i=0;i<4;i++){
            part=json_hex(this.peek());
            if(part<0){return -1;}
            result=result*16+part;
            position++;
        }
        return result;
    }

    int read_escape(){
        int point;point=this.peek();
        if(point<0){return -1;}
        position++;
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
        position++;
        if(this.peek()!=117){return -1;}
        position++;
        int second;second=this.read_hex4();
        if(second<56320 || second>57343){return -1;}
        return 65536+(first-55296)*1024+second-56320;
    }

    int parse_string(int event){
        if(this.peek()!=34){return this.fail();}
        position++;
        int point;
        while(position<input_length){
            point=input[position];
            position++;
            if(point==34){return event;}
            if(point==92){
                point=this.read_escape();
                if(point<0){return this.fail();}
            }else{
                if(point<32 || point>1114111 || (point>=55296 && point<=57343)){
                    return this.fail();
                }
            }
            token[token_length]=point;
            token_length++;
        }
        return this.fail();
    }

    int parse_digits(){
        int first;first=position;
        int point;point=this.peek();
        while(point>=48 && point<=57){
            position++;
            point=this.peek();
        }
        return position-first;
    }

    int is_value_end(){
        int point;point=this.peek();
        if(point==-1 || point==44 || point==93 || point==125 || json_space(point)==1){return 1;}
        return 0;
    }

    int parse_number(){
        int start;start=position;
        if(this.peek()==45){position++;}
        if(this.peek()==48){position++;}
        else{if(this.parse_digits()==0){return this.fail();}}
        if(this.peek()==46){
            position++;
            if(this.parse_digits()==0){return this.fail();}
        }
        int point;point=this.peek();
        if(point==101 || point==69){
            position++;
            point=this.peek();
            if(point==43 || point==45){position++;}
            if(this.parse_digits()==0){return this.fail();}
        }
        if(this.is_value_end()==0){return this.fail();}
        token_length=position-start;
        int i;
        for(i=0;i<token_length;i++){token[i]=input[start+i];}
        return JSON_NUMBER;
    }

    int parse_literal(int text[8], int count, int event){
        int i;
        for(i=0;i<count;i++){
            if(this.peek()!=text[i]){return this.fail();}
            position++;
        }
        if(this.is_value_end()==0){return this.fail();}
        return event;
    }

    int parse_value(){
        int point;point=this.peek();
        if(point==123 || point==91){
            if(depth>=64){return this.fail();}
            position++;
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
        position++;
        depth--;
        return event;
    }

    int advance(){
        if(failure>=0){return JSON_ERROR;}
        token_length=0;
        this.skip_space();
        if(depth==0){
            if(root_seen==0){root_seen=1;return this.parse_value();}
            if(position==input_length){return JSON_END;}
            return this.fail();
        }

        int frame;frame=depth-1;
        int mode;mode=frames[frame];
        int point;point=this.peek();
        if(mode==JSON_OBJECT_AFTER || mode==JSON_ARRAY_AFTER){
            if(mode==JSON_OBJECT_AFTER && point==125){return this.close_value(JSON_OBJECT_END);}
            if(mode==JSON_ARRAY_AFTER && point==93){return this.close_value(JSON_ARRAY_END);}
            if(point!=44){return this.fail();}
            position++;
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
            position++;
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

    int copy_text(int text[4096], int capacity){
        if(current!=JSON_KEY && current!=JSON_STRING && current!=JSON_NUMBER){return JSON_ERROR;}
        if(capacity<0){return JSON_ERROR;}
        if(capacity<=token_length){return JSON_SHORT_BUFFER;}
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
};

#endif
