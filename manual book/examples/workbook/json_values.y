import std.json as json;

result::Status main() {
    using auto signed_zero=json::stringify(-0.0)?;
    using auto names=json::stringify([u8"梨", u8"苹果"])?;
    println(signed_zero.view());
    println(names.view());
    return result::success();
}
