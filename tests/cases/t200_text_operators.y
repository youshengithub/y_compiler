text fruit() { return "葡"+"萄"; }

int main() {
    text name="猫🐈";
    auto label="你好"+name+"!";
    println(label);
    println(label[-2]);
    println(label[1:-1]);
    println((name+"梨")[1:]);
    println(fruit()[0]);
    println("春夏秋冬"[-1]);
    println("春夏秋冬"[:2]);
    println(label[-100:100]);
    println(len(label[4:1]));
    println(len(label[20:]));

    text previous=label;
    label+="?";
    println(previous);
    println(label);

    text mix="甲🍐乙🐈丙";
    int skip=-2;
    println(mix[::-1]);
    println(mix[1:5:2]);
    println(mix[::skip]);
    println(mix[4:1:skip]);
    println(len(mix[:-1:-1]));
    println(len(mix[::(-9223372036854775808)]));
    return 0;
}
