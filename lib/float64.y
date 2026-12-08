#ifndef __FLOAT64_Y__
#define __FLOAT64_Y__

int f64_from_int(int value){
    asm("I2F EAX $0\n");
}

int f64_to_int(int bits){
    asm("F2I EAX $0\n");
}

int f64_negate(int bits){
    asm("FNEG EAX $0\n");
}

int f64_add(int left,int right){
    asm("MOV EAX $0\nFADD EAX $1\n");
}

int f64_sub(int left,int right){
    asm("MOV EAX $0\nFSUB EAX $1\n");
}

int f64_mul(int left,int right){
    asm("MOV EAX $0\nFMUL EAX $1\n");
}

int f64_div(int left,int right){
    asm("MOV EAX $0\nFDIV EAX $1\n");
}

int f64_equal(int left,int right){
    asm("MOV EAX 0\nFEQUAL $0 $1\nJPIF 2\nMOV EAX 1\n");
}

int f64_less(int left,int right){
    asm("MOV EAX 0\nFLESS $0 $1\nJPIF 2\nMOV EAX 1\n");
}

void print_f64(int bits){
    asm("OUTF64 $0\n");
}

#endif
