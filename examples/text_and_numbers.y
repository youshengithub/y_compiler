result::Status main() {
    auto amount = text::parse_real("  1_024.50  ")?;
    auto guests = math::checked_gcd(24, 36)?;
    using auto labels = sorted(["样品 C", "样品 A", "样品 B"])?;
    println(f"总额 {amount}");
    println(f"可分成 {guests} 组");
    for (auto label in labels) {
        println(label);
    }
    return result::success();
}
