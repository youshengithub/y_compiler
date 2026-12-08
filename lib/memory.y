#ifndef __MEMORY_Y__
#define __MEMORY_Y__

// Move cells between validated spans, including overlapping spans.
int array_move(int destination[256], int source[256], int count){
    asm("HOST array_move\n");
    return EAX;
}

// A slice passes its starting cell and length as the last two arguments.
int array_move_view(int destination[256], const int source[]){
    asm("HOST array_move\n");
    return EAX;
}

// Disjoint views and views with the same start can be decoded in place.
int array_partially_overlaps(const int first[], const int second[]){
    if(len(first)==0 || len(second)==0){return 0;}
    int left;
    int right;
    // The two slice descriptors occupy cells 0 through 3.
    asm("MOV $4 $0\nMOV $5 $2\n");
    return left!=right && left<right+len(second) && right<left+len(first);
}

// Validate the whole byte span before copying, including overlapping spans.
int array_copy_bytes(int destination[256],int source[256],int count){
    asm("HOST array_copy_bytes\n");
    return EAX;
}

#endif
