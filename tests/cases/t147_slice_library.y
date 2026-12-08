#include <slices.y>

auto items=[3,1,2,2,7];
sort_slice(slice(items,0,4));
outnum(items[0]);out(32);
outnum(lower_bound_slice(items,2));out(32);
outnum(upper_bound_slice(items,2));out(32);
outnum(binary_search_slice(items,9));out(32);
outnum(binary_search_slice(slice(items,5,0),1));out(32);
outnum(copy_slice(slice(items,1,4),slice(items,0,4)));out(32);
outnum(items[4]);out(32);
outnum(copy_slice(slice(items,0,1),items));out(32);
outnum(items[0]);out(32);
fill_slice(slice(items,0,2),-8);
outnum(items[1]);out(10);

int text[8]="猫";
outnum(text_append(text,slice(text,0,1)));out(32);
print_text(text);out(32);
outnum(text_compare(text,"猫猫"));out(32);
outnum(text_compare("猫","猫猫"));out(32);
outnum(text_copy(slice(text,0,2),"long"));out(32);
print_line(text);

int number=94;
outnum(parse_int_text("18446744073709551616",&number));out(32);
outnum(number);out(32);
outnum(parse_int_text("-52",&number));out(32);
outnum(format_int_text(number,text));out(32);
print_text(text);out(32);

real measurement=0.0;
outnum(parse_real_text("1.25",&measurement));out(32);
outnum(format_real_text(measurement,text));out(32);
print_text(text);out(32);
outnum(format_real_text(5,slice(text,8,0),0));out(32);
outnum(text_length(slice(text,8,0)));
