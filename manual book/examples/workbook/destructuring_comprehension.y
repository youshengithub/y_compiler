result::Status main() {
    auto counts = {"梨": 2, "桃": 3};
    auto selected = [name for [name, count] in counts.items()? if count>=3];
    for (auto name in selected) {
        println(name);
    }
    return result::success();
}
