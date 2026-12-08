result::Status main() {
    println('\a'); println('\b'); println('\f'); println('\v');
    let text_value="\a\b\f\v";
    println(len(text_value));
    for(auto point in text_value) { println(point); }
    auto payload=b"\a\b\f\v";
    for(auto value in payload) { println(value); }
    return result::success();
}
