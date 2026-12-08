int acquired=0;

result::Result<collections::Dict<int>> fruit_counts() {
    acquired++;
    return counter(["梨","桃","梨"]);
}

result::Status main() {
    auto scores=dict<real>();
    for(auto key, value in scores) { println("unexpected entry"); }
    scores["甲"]=1.25;
    scores["乙"]=2.5;
    scores["删掉"]=99.0;
    scores.remove("删掉");
    using auto keys=scores.keys()?;
    using auto values=scores.values()?;
    real total=0.0;
    int visited=0;
    for(auto key, value in scores) {
        scores.clear();
        if(key=="甲" && value==1.25 || key=="乙" && value==2.5) { visited++; }
        total+=value;
    }
    println(visited);
    println(total);
    println(len(keys));
    println(values.sum());
    int called=0;
    for(auto key, auto count in fruit_counts()?) {
        if(key=="梨") { called=count; }
    }
    println(acquired);
    println(called);

    auto labels=dict<text>();
    {
        using auto first=f"新鲜{2}";
        labels["梨"]=first.view();
        labels["桃"]="清甜";
    }
    using auto label_values=labels.values()?;
    using auto entries=labels.items()?;
    auto selected=[key for key in labels if key=="梨"];
    println(len(selected));
    int from_loop=0;
    for(auto key, value in labels) {
        labels.clear();
        if(key=="梨" && value=="新鲜2" || key=="桃" && value=="清甜") { from_loop++; }
    }
    println(from_loop);
    bool preserved="新鲜2" in label_values;
    println(preserved);
    for(auto entry in entries) {
        if(entry.first=="梨") { println(entry.second); }
    }
    auto groups={"北":[2,3],"南":[4]};
    int groups_seen=0;
    for(auto key in groups) {
        if(key=="北" || key=="南") { groups_seen++; }
    }
    println(groups_seen);
    return result::success();
}
