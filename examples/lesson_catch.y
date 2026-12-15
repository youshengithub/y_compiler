int main() {
    int groups = 3;
    try {
        if (groups == 0) {
            result::failure_with(-2, "empty")?;
        }
        outnum(12 / groups);
    } catch (result::Error err) {
        outnum(err.code);
    }
    return 0;
}
