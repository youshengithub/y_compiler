int checked_step(int step) {
    asm("RSTEP 0 $0 0\n");
    return EAX;
}

export class range {
    // The loop and len() read these three numbers in field order.
    private int first;
    private int limit;
    private int stride;

    void init(int stop) {
        first=0;
        limit=stop;
        stride=1;
    }

    void init(int start, int stop, int step=1) {
        first=start;
        limit=stop;
        stride=checked_step(step);
    }
};

export bool any(const bool values[]) {
    for(auto value in values) {
        if(value) { return true; }
    }
    return false;
}

export bool all(const bool values[]) {
    for(auto value in values) {
        if(!value) { return false; }
    }
    return true;
}
