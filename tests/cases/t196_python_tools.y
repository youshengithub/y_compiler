data class User {
    text name;
    int score;
};

result::Status main() {
    auto user=User(score=8,name="小林");
    auto same=User("小林",8);
    auto other=User("小周",8);
    println(user);
    if(user==same && user!=other) { println("same fields"); }

    using auto words=list(["梨","桃","梨"])?;
    using auto counts=counter(words)?;
    println(counts["梨"]);
    using auto direct=counter(["甲","甲","乙"])?;
    println(direct["甲"]);

    using auto totals=defaultdict();
    totals.append("北",3)?;
    totals.append("北",7)?;
    auto north=totals["北"];
    println(north.sum());
    using auto grouped=text_groups();
    grouped.append("水果","梨")?;
    grouped.append("水果","桃")?;
    auto fruit=grouped["水果"];
    grouped.remove("水果");
    using auto joined=fruit.join("/")?;
    println(joined.view());

    using auto root=path("manual book/examples/workbook/fixtures")?;
    auto note=root / "python_lines.txt";
    using auto contents=fs::read_text(note)?;
    println(len(contents.view()));
    using auto suffix=note.suffix()?;
    println(suffix.view());
    using auto parent=note.parent()?;
    bool parent_matches=parent.view()==root.view();
    println(parent_matches);
    using auto matches=root.glob("python_*.???")?;
    println(len(matches));
    bool found=note.view() in matches;
    println(found);
    return result::success();
}
