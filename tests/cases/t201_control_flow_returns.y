result::Result<int> wait_for_value(int value) {
    while((true)) {
        if(value>0) { return result::ok(value); }
        value++;
        continue;
    }
}

bool first_iteration() {
    do { return true; } while(false);
}

int[2] ready_values() {
    if(true) { return [20,22]; }
}

result::Result<int> from_switch(int choice) {
    switch(choice) {
    case 7:
        choice=99;
    case 8:
        return result::ok(choice);
    default:
        return result::ok(42);
    }
}

bool after_switch_break() {
    while(true) {
        switch(1) {
        case 1:
            break;
        default:
            break;
        }
        return true;
    }
}

result::Result<int> try_both_paths(bool fail) {
    try {
        if(fail) { result::failure(-17)?; }
        return result::ok(11);
    } catch(result::Error failure) {
        return result::ok(failure.code);
    }
}

result::Result<int> main() {
    println(wait_for_value(-3)?);
    println(first_iteration());
    auto values=ready_values();
    println(values[0]+values[1]);
    println(from_switch(7)?);
    println(from_switch(8)?);
    println(from_switch(4)?);
    println(after_switch_break());
    println(try_both_paths(false)?);
    println(try_both_paths(true)?);
    return result::ok(0);
}
