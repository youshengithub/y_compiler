result::Status main() {
    using auto once=hash::sha256("abc")?;
    auto running=hash::Sha256();
    running.update(b"ab")?;
    using auto partial=running.hexdigest()?;
    running.update(b"c")?;
    using auto complete=running.hexdigest()?;
    using auto raw=running.digest()?;
    println(partial.view());
    bool same=once.view()==complete.view();
    println(same);
    println(raw.size());
    println(complete.view());
    return result::success();
}
