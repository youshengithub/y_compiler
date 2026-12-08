result::Status main() {
    using auto pending = path(u8"manual-draft-演示.tmp")?;
    using auto target = path(u8"manual-draft-演示.txt")?;
    let pending_exists = pending.exists()?;
    let target_exists = target.exists()?;
    if (pending_exists || target_exists) {
        return result::failure_with(-1, u8"请在没有同名文件的练习目录运行");
    }

    target.write_text(u8"上次\n")?;
    pending.write_text(u8"本次\n")?;
    using auto published = pending.replace(target.view())?;
    using auto saved = published.read_text()?;
    out(saved.view());
    println(pending.exists()?);

    published.unlink()?;
    published.unlink(missing_ok=true)?;
    println(published.exists()?);
    return result::success();
}
