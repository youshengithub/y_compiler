#define BASE 4
#define ADD(x,y) ((x)+(y))
const int WIDTH=BASE*2;
#undef BASE
#define BASE 10
enum Bands {
    Low=ADD(WIDTH,2),
    Mid,
    High=Mid*2,
};
const int QUOTIENT=-7/3;const int REMAINDER=-7%3;
const int MINIMUM=-0x8000_0000_0000_0000;
const int LETTER='A'+1;
const bool ENABLED=(High==22) && (1 || 1/0);
int slots[WIDTH];
slots[WIDTH-1]=Mid;
outnum(len(slots));out(32);outnum(slots[7]);out(32);outnum(BASE);out(32);
switch(High){case High:outnum(3*Low);break;default:out(88);}
out(32);outnum(QUOTIENT);out(32);outnum(REMAINDER);out(32);
outnum(MINIMUM);out(32);outnum(!ENABLED);out(32);out(LETTER);
