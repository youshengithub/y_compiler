int touched;

int tick() {
    touched++;
    return touched;
}

class Item {
    int value;
    void init(int initial) { value=initial; }

    result::Result<Item> next(int amount,bool fail=false) const {
        if(fail) { return result::err_with<Item>(-12,"middle"); }
        return result::ok(Item(value+amount));
    }
};

result::Result<Item> start(int mode) {
    if(mode==1) { return result::err_with<Item>(-11,"first"); }
    return result::ok(Item(40));
}

class Lease {
    void close() { println("closed"); }
};

int guarded(int mode) {
    try {
        using auto local=Lease();
        int value=100+start(mode)?.next(tick(),fail=mode==2)?.next(tick())?.value;
        println(value);
        return value;
    } catch(result::Error error) {
        println(error.code);
        println(error.message);
        return 0;
    }
}

class Sequence {
    int values[2];
};

result::Result<Sequence> two_values() {
    Sequence ready;
    ready.values[0]=10;
    ready.values[1]=20;
    return result::ok(ready);
}

result::Result<text> sample_text() {
    return result::ok("甲🍐尾");
}

result::Status main() {
    guarded(1);
    println(touched);
    guarded(2);
    println(touched);
    guarded(0);
    println(touched);

    let item=start(0);
    println(item?.value);
    println(item?.next(2)?.value);
    println(two_values()?.values[1]);
    println(sample_text()?[1]);
    return result::success();
}
