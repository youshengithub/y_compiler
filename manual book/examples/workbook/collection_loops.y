result::Status main() {
    using auto readings = list([1.25, 2.5, 3.75])?;
    readings.append(4.5)?;
    using auto counts = dict([pair(u8"梨", 0), pair(u8"苹果", 3)])?;

    io::print_format("list={}; dictionary={}\n", len(readings), len(counts))?;
    for (auto index, auto value in readings) {
        io::print_format("{}: {}\n", index, value)?;
    }
    io::print_format("sum={}; min={}; max={}\n",
        readings.sum(), readings.min().value_or(0.0), readings.max().value_or(0.0))?;

    auto [name, count] = pair(u8"苹果", counts.get("苹果").value_or(-1));
    io::print_format("{}: {}\n", name, count)?;
    io::print_format("梨: {}; 橙子: {}\n",
        counts.get("梨").value_or(-1), counts.get("橙子").value_or(-1))?;
    return result::success();
}
