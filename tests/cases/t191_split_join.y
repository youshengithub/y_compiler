result::Result<collections::TextList> make_labels() {
    using auto temporary=text::concat("甲", "、乙")?;
    return collections::split(temporary.view(), "、");
}

result::Status main() {
    using auto fields=split("苹果🙂梨🙂🙂桃🙂", "🙂")?;
    using auto joined=fields.join(" / ")?;
    println(len(fields));
    println(joined.view());
    using auto reconstructed=fields.join(separator="🙂")?;
    bool matches=reconstructed.view()==u8"苹果🙂梨🙂🙂桃🙂";
    println(matches);

    using auto empty=collections::TextList();
    using auto empty_join=empty.join("unused")?;
    println(len(empty_join.view()));
    using auto single=split("", ",")?;
    println(len(single));
    using auto field=single.get(0)?;
    println(len(field.view()));
    auto invalid=split("a,b", "");
    println(invalid.error().code);

    {
        using auto labels=make_labels()?;
        using auto compact=labels.join()?;
        labels.clear();
        println(compact.view());
    }

    using auto binary=split("a\0b\0", "\0")?;
    using auto binary_join=binary.join(u8"\0")?;
    println(len(binary));
    bool binary_matches=binary_join.view()==u8"a\0b\0";
    println(binary_matches);
    return result::success();
}
