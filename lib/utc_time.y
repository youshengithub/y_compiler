#ifndef __UTC_TIME_Y__
#define __UTC_TIME_Y__

#include <system.y>

#define UTC_DAY_MILLIS 86400000
#define UTC_EPOCH_DAY 719162
#define UTC_MIN_MILLIS -62135596800000
#define UTC_MAX_MILLIS 253402300799999

int utc_leap_year(int year){
    if(year%400==0 || (year%4==0 && year%100!=0)){return 1;}
    return 0;
}

int utc_month_days(int year, int month){
    if(month<1 || month>12){return 0;}
    if(month==2){return 28+utc_leap_year(year);}
    if(month==4 || month==6 || month==9 || month==11){return 30;}
    return 31;
}

int utc_start_year(int year){
    int prior;prior=year-1;
    return 365*prior+prior/4-prior/100+prior/400;
}

int utc_read_digits(int input[24], int start, int length){
    int value;value=0;
    int i;int digit;
    for(i=0;i<length;i++){
        digit=input[start+i];
        if(digit<48 || digit>57){return -1;}
        value=value*10+(digit-48);
    }
    return value;
}

void utc_write_digits(int output[25], int start, int length, int value){
    int i;
    for(i=length-1;i>=0;i--){
        output[start+i]=48+value%10;
        value=value/10;
    }
}

class UtcDateTime{
    int year;
    int month;
    int day;
    int hour;
    int minute;
    int second;
    int millisecond;

    int valid(int y,int m,int d,int h,int min,int sec,int ms){
        if(y<1 || y>9999 || d<1 || d>utc_month_days(y,m)){return 0;}
        if(h<0 || h>23 || min<0 || min>59 || sec<0 || sec>59 || ms<0 || ms>999){return 0;}
        return 1;
    }

    int set(int y,int m,int d,int h,int min,int sec,int ms){
        if(this.valid(y,m,d,h,min,sec,ms)==0){return -1;}
        year=y;month=m;day=d;hour=h;minute=min;second=sec;millisecond=ms;
        return 0;
    }

    int from_millis(int value){
        if(value<UTC_MIN_MILLIS || value>UTC_MAX_MILLIS){return -1;}
        int ordinal;ordinal=value/UTC_DAY_MILLIS+UTC_EPOCH_DAY;
        int part;part=value%UTC_DAY_MILLIS;
        int first;int last;int middle;
        first=1;last=10000;
        while(last-first>1){
            middle=(first+last)/2;
            if(utc_start_year(middle)>ordinal){last=middle;}
            else{first=middle;}
        }
        int y;int m;int days;
        y=first;m=1;
        ordinal-=utc_start_year(y);
        days=utc_month_days(y,m);
        while(ordinal>=days){
            ordinal-=days;
            m++;
            days=utc_month_days(y,m);
        }
        year=y;month=m;day=ordinal+1;
        hour=part/3600000;minute=(part/60000)%60;second=(part/1000)%60;millisecond=part%1000;
        return 0;
    }

    int to_millis(int result[1]){
        if(this.valid(year,month,day,hour,minute,second,millisecond)==0){return -1;}
        int ordinal;ordinal=utc_start_year(year)+day-1-UTC_EPOCH_DAY;
        int m;
        for(m=1;m<month;m++){ordinal+=utc_month_days(year,m);}
        result[0]=ordinal*UTC_DAY_MILLIS+hour*3600000+minute*60000+second*1000+millisecond;
        return 0;
    }

    int now(){
        return this.from_millis(unix_millis());
    }

    // Accept seconds or one to three fractional digits, always in UTC.
    int parse(int input[24], int length){
        if(length!=20 && (length<22 || length>24)){return -1;}
        if(input[4]!=45 || input[7]!=45 || input[10]!=84 || input[13]!=58 ||
           input[16]!=58 || input[length-1]!=90){return -1;}
        int ms;ms=0;
        if(length>20){
            if(input[19]!=46){return -1;}
            ms=utc_read_digits(input,20,length-21);
            if(ms<0){return -1;}
            if(length==22){ms*=100;}
            if(length==23){ms*=10;}
        }
        return this.set(utc_read_digits(input,0,4),utc_read_digits(input,5,2),
                        utc_read_digits(input,8,2),utc_read_digits(input,11,2),
                        utc_read_digits(input,14,2),utc_read_digits(input,17,2),ms);
    }

    // Write exactly YYYY-MM-DDTHH:mm:ss.sssZ and terminate with zero.
    int format(int output[25], int capacity){
        if(this.valid(year,month,day,hour,minute,second,millisecond)==0){return -1;}
        if(capacity<25){return -2;}
        utc_write_digits(output,0,4,year);
        output[4]=45;
        utc_write_digits(output,5,2,month);
        output[7]=45;
        utc_write_digits(output,8,2,day);
        output[10]=84;
        utc_write_digits(output,11,2,hour);
        output[13]=58;
        utc_write_digits(output,14,2,minute);
        output[16]=58;
        utc_write_digits(output,17,2,second);
        output[19]=46;
        utc_write_digits(output,20,3,millisecond);
        output[23]=90;output[24]=0;
        return 24;
    }
};

#endif
