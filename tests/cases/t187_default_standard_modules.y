namespace project {
    void println(int value) {
        outnum(value + 10); out(" ");
    }

    void run() {
        println(2);
    }
}

result::Status main() {
    project::run();
    for (auto index in range(3)) {
        outnum(index); out(" ");
    }
    using auto numbers = collections::list([20, 22])?;
    io::println(len(numbers));
    println(math::checked_add(numbers.get(0)?, numbers.get(1)?)?);
    println(false);
    return result::success();
}
