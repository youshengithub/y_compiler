extern record quotient(i32 quot,i32 rem) as div_t;
extern c quotient divide(i32 numerator,i32 denominator) as div;

int parts[2];
divide(17,5,&parts[0]);
outnum(parts[0]);out(32);outnum(parts[1]);out(10);
