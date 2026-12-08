int evaluations;

int next_value() {
    evaluations++;
    return evaluations;
}

result::Status main() {
    using auto scores=list([4,5,6])?;
    scores[-1]=9;
    println(scores[0]);
    println(scores[-1]);
    if(9 in scores) { println("found"); }
    auto tail=scores[-2:];
    auto prefix=scores[:-1];
    auto empty=scores[99:100];
    scores[1]=15;
    println(tail.sum());
    println(prefix.sum());
    println(len(empty));

    auto counts={"梨":2,"苹果":4,"梨":5,};
    counts["桃"]=7;
    println(counts["梨"]);
    println(counts["桃"]);
    if("梨" in counts) { println(len(counts)); }
    auto cities={"四川":"成都"};
    auto city=cities["四川"];
    cities["四川"]="绵阳";
    println(city.view());
    using auto names=list(["甲","乙"])?;
    auto last=names[-1];
    names.clear();
    println(last.view());

    println(f"{next_value()} + {next_value()} = {1 + 2} {{合计}}");
    auto label=f"共 {len(counts)} 个";
    println(label.view());
    println(evaluations);

    try {
        println(scores[99]);
    } catch(result::Error error) { println(error.code); }
    try {
        println(counts["缺键"]);
    } catch(result::Error error) { println(error.message); }
    return result::success();
}
