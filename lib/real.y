#ifndef __REAL_Y__
#define __REAL_Y__

#define REAL_PI 3.141592653589793238462643383279502884
#define REAL_TAU 6.283185307179586476925286766559005768
#define REAL_E 2.718281828459045235360287471352662498

// Parse a decimal field and write the result only on success.
int parse_real(int text[256], int count, ref real result){
    asm("HOST parse_real\n");
    return EAX;
}

// Write a zero-terminated decimal with 1 to 17 significant digits.
// Return the length, -1 for invalid arguments, or -2 for a short buffer.
int format_real(real value, int digits, int text[256], int capacity){
    asm("HOST format_real\n");
    return EAX;
}

int real_to_f32_bits(real value){
    asm("F64TOF32 EAX $0\n");
}

real real_from_f32_bits(int bits){
    asm("F32TOF64 EAX $0\n");
}

real sqrt_real(real value){
    asm("FSQRT EAX $0\n");
}

real sin_real(real radians){
    asm("FSIN EAX $0\n");
}

real cos_real(real radians){
    asm("FCOS EAX $0\n");
}

real tan_real(real radians){
    asm("FTAN EAX $0\n");
}

real asin_real(real value){
    asm("FASIN EAX $0\n");
}

real acos_real(real value){
    asm("FACOS EAX $0\n");
}

real atan_real(real value){
    asm("FATAN EAX $0\n");
}

real atan2_real(real y, real x){
    asm("MOV EAX $0\nFATAN2 EAX $1\n");
}

real exp_real(real value){
    asm("FEXP EAX $0\n");
}

real expm1_real(real value){
    asm("FEXPM1 EAX $0\n");
}

real log_real(real value){
    asm("FLOG EAX $0\n");
}

real log1p_real(real value){
    asm("FLOG1P EAX $0\n");
}

real log2_real(real value){
    asm("FLOG2 EAX $0\n");
}

real log10_real(real value){
    asm("FLOG10 EAX $0\n");
}

real pow_real(real base, real exponent){
    asm("MOV EAX $0\nFPOW EAX $1\n");
}

real hypot_real(real x, real y){
    asm("MOV EAX $0\nFHYPOT EAX $1\n");
}

real fmod_real(real dividend, real divisor){
    asm("MOV EAX $0\nFFMOD EAX $1\n");
}

real abs_real(real value){
    return real_from_bits(real_bits(value)&0x7fff_ffff_ffff_ffff);
}

int is_nan_real(real value){
    return real_bits(abs_real(value))>0x7ff0_0000_0000_0000;
}

int is_infinite_real(real value){
    return real_bits(abs_real(value))==0x7ff0_0000_0000_0000;
}

int is_finite_real(real value){
    return real_bits(abs_real(value))<0x7ff0_0000_0000_0000;
}

real floor_real(real value){
    if(!is_finite_real(value) || value==0 || abs_real(value)>=4_503_599_627_370_496.0){return value;}
    real whole=to_real(to_int(value));
    if(whole>value){return whole-1;}
    return whole;
}

real ceil_real(real value){
    if(!is_finite_real(value) || value==0 || abs_real(value)>=4_503_599_627_370_496.0){return value;}
    real whole=to_real(to_int(value));
    if(whole<value){return whole+1;}
    if(whole==0){return -0.0;}
    return whole;
}

#endif
