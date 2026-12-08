class Point {
    real x;
    real y;

    Point snapshot(){
        return this;
    }
};

Point make_point(real x, real y){
    Point point;
    point.x=x;
    point.y=y;
    return point;
}

auto original=make_point(1.25,2.5);
Point saved=original.snapshot();
original.x=0;
outnum(saved.x);
out(32);
outnum(saved.y);
out(10);
