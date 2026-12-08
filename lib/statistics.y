#ifndef __STATISTICS_Y__
#define __STATISTICS_Y__

#include <real.y>

real statistics_max_magnitude(const real values[]){
    real largest=0.0;
    for(auto value in values){
        real magnitude=abs_real(value);
        if(is_nan_real(magnitude)){return magnitude;}
        if(magnitude>largest){largest=magnitude;}
    }
    return largest;
}

real statistics_scaled_sum(const real values[], real scale){
    real total=0.0;
    real correction=0.0;
    for(auto item in values){
        real value=item/scale;
        real next=total+value;
        if(!is_finite_real(next)){
            total=next;
            correction=0.0;
            continue;
        }
        if(abs_real(total)>=abs_real(value)){correction+=(total-next)+value;}
        else{correction+=(value-next)+total;}
        total=next;
    }
    return total+correction;
}

real sum_real(const real values[]){
    real total=statistics_scaled_sum(values,1.0);
    if(is_finite_real(total)){return total;}
    real scale=statistics_max_magnitude(values);
    if(!is_finite_real(scale)||scale==0){return total;}
    return statistics_scaled_sum(values,scale)*scale;
}

real mean_real(const real values[]){
    int count=len(values);
    if(count==0){return real_from_bits(0x7ff8_0000_0000_0000);}
    real total=statistics_scaled_sum(values,1.0);
    if(is_finite_real(total)){return total/count;}
    real scale=statistics_max_magnitude(values);
    if(!is_finite_real(scale)||scale==0){return total/count;}
    return (statistics_scaled_sum(values,scale)/count)*scale;
}

class StatisticsMoments{
    real scale=0.0;
    real mean_square=0.0;
};

StatisticsMoments statistics_moments(const real values[], int sample){
    StatisticsMoments result;
    int count=len(values);
    int divisor=count-(sample!=0);
    real center=mean_real(values);
    if(divisor<=0||!is_finite_real(center)){
        result.mean_square=real_from_bits(0x7ff8_0000_0000_0000);
        return result;
    }
    for(auto value in values){
        real distance=abs_real(value-center);
        if(distance>result.scale){result.scale=distance;}
    }
    if(result.scale==0){return result;}
    if(!is_finite_real(result.scale)){result.scale=statistics_max_magnitude(values);}
    real remainder=0.0;
    real squares=0.0;
    real correction=0.0;
    for(auto value in values){
        real distance=value-center;
        real scaled=0.0;
        if(is_finite_real(distance)){scaled=distance/result.scale;}
        else{scaled=value/result.scale-center/result.scale;}
        remainder+=scaled;
        real square=scaled*scaled;
        real next=squares+square;
        if(squares>=square){correction+=(squares-next)+square;}
        else{correction+=(square-next)+squares;}
        squares=next;
    }
    real centered=squares+correction-remainder*(remainder/count);
    if(centered>0){result.mean_square=centered/divisor;}
    return result;
}

real variance_real(const real values[], int sample=0){
    auto moments=statistics_moments(values,sample);
    return (moments.scale*moments.mean_square)*moments.scale;
}

real stddev_real(const real values[], int sample=0){
    auto moments=statistics_moments(values,sample);
    return sqrt_real(moments.mean_square)*moments.scale;
}

real norm_real(const real values[]){
    real scale=statistics_max_magnitude(values);
    if(!is_finite_real(scale)||scale==0){return scale;}
    real squares=0.0;
    real correction=0.0;
    for(auto value in values){
        real scaled=value/scale;
        real square=scaled*scaled;
        real next=squares+square;
        if(squares>=square){correction+=(squares-next)+square;}
        else{correction+=(square-next)+squares;}
        squares=next;
    }
    return sqrt_real(squares+correction)*scale;
}

#endif
