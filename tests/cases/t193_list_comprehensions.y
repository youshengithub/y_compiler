int opened;
int checked;
int converted;

result::Result<collections::List<int>> source() {
    opened++;
    return list([4, 1, 3, 2]);
}

bool select(int value) {
    checked++;
    return value > 2;
}

real convert(int value) {
    converted++;
    return value / 2.0;
}

result::Result<int> reject(int value) {
    if(value==3) { return result::err_with<int>(-9, "bad value"); }
    return result::ok(value*10);
}

auto forward_sum() {
    try {
        auto values = [half(item) for item in [1,4]];
        return values.sum();
    } catch(result::Error error) {
        return 0;
    }
}

auto half(int value) { return value/2.0; }

result::Status main() {
    auto numbers = [convert(item) for item in source()? if select(item)];
    for(auto item in numbers) { println(item); }
    println(opened);
    println(checked);
    println(converted);

    auto item=99;
    using auto values = [item*item for item in [1,2,3,4] if item%2==0];
    println(values.sum());
    println(item);
    auto empty = [item for item in values if item<0];
    println(len(empty));
    println(empty.sum());

    auto labels = [text::trim(word)? for word in split(" 梨 , , 苹果 ", ",")? if len(word)>1];
    using auto joined=labels.join("/")?;
    println(joined.view());
    auto repeated = ["点" for step in range(2)];
    println(len(repeated));

    try {
        auto failed = [reject(value)? for value in [1,2,3,4]];
        println("unexpected");
    } catch(result::Error error) {
        println(error.code);
        println(error.message);
    }
    println(forward_sum());
    return result::success();
}
