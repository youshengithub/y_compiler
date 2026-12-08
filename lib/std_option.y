export class Option<T> {
    private bool present;
    private T payload;

    bool is_some() const {
        return present;
    }

    borrow T value() const {
        return payload;
    }

    borrow(this, fallback) T value_or(T fallback) const {
        if(present) { return payload; }
        return fallback;
    }

    borrow T value_or_else<F>(F fallback) const {
        if(present) { return payload; }
        return fallback();
    }

    void set(T value) {
        payload=value;
        present=true;
    }
};

export borrow(value) Option<T> some<T>(T value) {
    auto option=Option<T>();
    option.set(value);
    return option;
}

export Option<T> none<T>() {
    return Option<T>();
}
