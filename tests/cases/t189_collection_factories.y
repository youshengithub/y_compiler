result::Status main() {
    using auto scores=list([2,8,5])?;
    using auto counts=dict([pair(u8"梨",0),pair(u8"苹果",3)])?;
    auto [name, count, found]=triple(u8"梨", counts.get("梨").value_or(-1), counts.contains("梨"));
    out(name); out(" "); outnum(count); out(" "); outnum(found); out(" ");
    outnum(scores.sum()); out(" ");
    outnum(scores.min().value_or(-1)); out(" ");
    outnum(scores.max().value_or(-1)); out(" ");
    scores.clear();
    outnum(scores.sum()); out(" ");
    outnum(scores.min().is_some()); out(" ");
    outnum(scores.max().is_some());
    return result::success();
}
