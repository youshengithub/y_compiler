#ifndef __MEMORY_Y__
#define __MEMORY_Y__

// Move cells between validated spans, including overlapping spans.
int array_move(int destination[256], int source[256], int count){
    asm("SYS 112\n");
    return EAX;
}

// Validate the whole byte span before copying, including overlapping spans.
int array_copy_bytes(int destination[256],int source[256],int count){
    asm("SYS 116\n");
    return EAX;
}

#endif
