result::Status main() {
    auto doubled = [score * 2 for score in [8, -1, 5, 0] if score > 0];
    for (auto score in doubled) {
        println(score);
    }

    using auto fields = split(" 梨 ,, 苹果 ", ",")?;
    auto labels = [text::trim(name)? for name in fields if len(name) > 0];
    using auto summary = labels.join(" / ")?;
    println(summary.view());
    return result::success();
}
