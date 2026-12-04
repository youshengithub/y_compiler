#ifndef __STOPWATCH_Y__
#define __STOPWATCH_Y__

#include <system.y>

class Stopwatch{
    int started;
    int saved;
    int running;

    void init(){
        started=0;
        saved=0;
        running=0;
    }

    int resume(){
        if(running!=0){return -1;}
        int now;now=monotonic_millis();
        if(now<0){return -1;}
        started=now;
        running=1;
        return 0;
    }

    int elapsed(){
        if(running==0){return saved;}
        int now;now=monotonic_millis();
        if(now<started || now-started>9223372036854775807-saved){return -1;}
        return saved+(now-started);
    }

    int pause(){
        if(running==0){return -1;}
        int total;total=this.elapsed();
        if(total<0){return -1;}
        saved=total;
        running=0;
        return total;
    }

    int restart(){
        int now;now=monotonic_millis();
        if(now<0){return -1;}
        started=now;
        saved=0;
        running=1;
        return 0;
    }
};

class Deadline{
    int end;
    int active;

    void init(){
        end=0;
        active=0;
    }

    int start(int milliseconds){
        if(milliseconds<0){return -1;}
        int now;now=monotonic_millis();
        if(now<0 || milliseconds>9223372036854775807-now){return -1;}
        end=now+milliseconds;
        active=1;
        return 0;
    }

    int remaining(){
        if(active==0){return -1;}
        int now;now=monotonic_millis();
        if(now<0){return -1;}
        if(now>=end){return 0;}
        return end-now;
    }

    int expired(){
        int left;left=this.remaining();
        if(left<0){return -1;}
        if(left==0){return 1;}
        return 0;
    }
};

#endif
