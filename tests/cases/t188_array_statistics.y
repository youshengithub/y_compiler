real samples[3]=[4.5, 1.25, 8];
bool flags[3]=[true,false,true];

outnum(sum([1,2,3])); out(" ");
outnum(sum(slice(samples,1,2))); out(" ");
outnum(min(samples).value_or(-1.0)); out(" ");
outnum(max(samples).value_or(-1.0)); out(" ");
outnum(sum(slice(samples,0,0))); out(" ");
outnum(min(slice(samples,0,0)).is_some()); out(" ");
outnum(max(slice(samples,0,0)).is_some()); out(" ");
outnum(any(flags)); out(" ");
outnum(all(flags)); out(" ");
outnum(any(slice(flags,0,0))); out(" ");
outnum(all(slice(flags,0,0)));
