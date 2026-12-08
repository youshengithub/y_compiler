result::Status main() {
    using auto line = io::read_line()?;
    text phrase = line.value_or("梨 桃 梨");
    using auto words = split(phrase, " ")?;

    auto counts = dict();
    for (auto word in words) {
        if (len(word) > 0) {
            counts[word] = counts.get(word).value_or(0) + 1;
        }
    }
    for (auto word, count in counts) {
        println(f"{word}: {count}");
    }
    return result::success();
}
