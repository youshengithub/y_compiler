#ifndef __CHECKED_MATH_Y__
#define __CHECKED_MATH_Y__

#define CHECKED_MIN_INT -9223372036854775808
#define CHECKED_MAX_INT 9223372036854775807

// Operations return 1 on success and leave the result unchanged on failure.
namespace checked{
    int add(int left,int right,ref int result){
        if(right>0 && left>CHECKED_MAX_INT-right){return 0;}
        if(right<0 && left<CHECKED_MIN_INT-right){return 0;}
        result=left+right;
        return 1;
    }

    int subtract(int left,int right,ref int result){
        if(right>0 && left<CHECKED_MIN_INT+right){return 0;}
        if(right<0 && left>CHECKED_MAX_INT+right){return 0;}
        result=left-right;
        return 1;
    }

    int multiply(int left,int right,ref int result){
        if(left==0 || right==0){result=0;return 1;}
        if(right==1){result=left;return 1;}
        if(right==-1){return subtract(0,left,&result);}

        // Negative magnitudes can represent abs(INT64_MIN).
        int a=left;
        int b=right;
        if(a>0){a=0-a;}
        if(b>0){b=0-b;}
        int limit=0-CHECKED_MAX_INT;
        if((left<0 && right>0) || (left>0 && right<0)){limit=CHECKED_MIN_INT;}
        if(a<0-(limit/b)){return 0;}
        result=left*right;
        return 1;
    }

    int divide(int left,int right,ref int result){
        if(right==0 || (left==CHECKED_MIN_INT && right==-1)){return 0;}
        result=left/right;
        return 1;
    }

    int power(int base,int exponent,ref int result){
        if(exponent<0){return 0;}
        int value=1;
        while(exponent>0){
            if(exponent%2==1 && !multiply(value,base,&value)){return 0;}
            exponent=exponent/2;
            if(exponent>0 && !multiply(base,base,&base)){return 0;}
        }
        result=value;
        return 1;
    }

    int factorial(int number,ref int result){
        if(number<0 || number>20){return 0;}
        int value=1;
        for(int index=2;index<=number;index++){value*=index;}
        result=value;
        return 1;
    }

    int gcd(int left,int right,ref int result){
        if(left>0){left=0-left;}
        if(right>0){right=0-right;}
        while(right!=0){
            int remainder=left%right;
            left=right;
            right=remainder;
        }
        return subtract(0,left,&result);
    }

    int lcm(int left,int right,ref int result){
        if(left==0 || right==0){result=0;return 1;}
        int divisor;
        int value;
        if(!gcd(left,right,&divisor) || !multiply(left/divisor,right,&value)){return 0;}
        if(value<0){return subtract(0,value,&result);}
        result=value;
        return 1;
    }
}

#endif
