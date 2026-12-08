result::Status main() {
    text spelling = "Cafe\u0301";
    using auto name = unicode::normalize(spelling)?;
    println(name.view());
    println(len(name.view()));

    using auto label = unicode::normalize("Ｃａｆｅ①", "NFKC")?;
    println(label.view());
    return result::success();
}
