import std.collections as c;
import std.result as result;
import std.text as strings;

result::Status main() {
    using auto churn=c::Dict<real>();
    for(int index=0;index<6;index++) {
        using auto key=strings::decimal(index)?;
        churn.set(key.view(),index+0.5)?;
    }
    for(int index=0;index<5;index++) {
        using auto key=strings::decimal(index)?;
        churn.remove(key.view());
    }
    churn.set("new",2.5)?;
    if(churn.size()!=2 || churn.get("5").value_or(-1.0)!=5.5) {
        return result::failure_with(5, "rebuilding deleted slots lost a real value");
    }

    using auto values=c::Dict<int>();
    values.set("a",1)?;
    values.set("i",2)?;
    values.set("q",3)?;
    if(!values.remove("a") || values.get("q").value_or(-1)!=3) {
        return result::failure_with(1, "a deleted slot hid a colliding key");
    }
    values.set("y",4)?;
    values.set("i",0)?;
    if(values.size()!=3 || values.get("i").value_or(-1)!=0) {
        return result::failure_with(2, "dictionary replacement changed the size");
    }
    values.set("",5)?;
    values.set(u8"中\0Y",6)?;
    for(int index=0;index<200;index++) {
        using auto key=strings::decimal(index)?;
        values.set(key.view(),index)?;
    }
    int total=0;
    for(int index=0;index<200;index++) {
        using auto key=strings::decimal(index)?;
        auto item=values.get(key.view());
        if(!item.is_some()) { return result::failure_with(3, "a copied key was lost"); }
        total+=item.value();
        if(index%2==0 && !values.remove(key.view())) {
            return result::failure_with(4, "could not delete a copied key");
        }
    }
    outnum(total); out(" "); outnum(values.size()); out(" ");
    outnum(values.get("").value_or(-1)); out(" ");
    outnum(values.get(u8"中\0Y").value_or(-1)); out(" ");
    outnum(values.get("中").value_or(-1)); out(" ");
    values.clear();
    values.set("again",10)?;
    outnum(values.size()); out(" "); outnum(values.get("again").value_or(-1));
    return result::success();
}
