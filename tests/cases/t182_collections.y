import std.collections as c;
import std.result as result;

result::Status main() {
    using auto scores=c::list([1.25,2.5])?;
    scores.append(3.5)?;
    scores.set(-1,4.5)?;
    outnum(scores.pop()?); out(" ");
    outnum(scores.get(-1)?); out(" ");
    outnum(scores.size()); out(" ");
    outnum(scores.get(-3).is_ok()); out(" ");
    scores.clear();
    outnum(scores.pop().is_ok()); out("\n");

    using auto counts=c::dict([c::pair(u8"苹果",2),c::pair(u8"梨",3),c::pair(u8"苹果",0)])?;
    auto [name,count,found]=c::triple(u8"苹果",counts.get("苹果").value_or(-1),counts.contains("苹果"));
    out(name); out(" "); outnum(count); out(" "); outnum(found); out(" ");
    outnum(counts.get("不存在").value_or(-1)); out(" ");
    outnum(counts.remove("梨")); out(" "); outnum(counts.size());
    return result::success();
}
