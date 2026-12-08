#ifndef __RESULT_Y__
#define __RESULT_Y__

#ifndef Y_RESULT_MODULE
#define Y_RESULT_DECLARE(declaration) declaration
#else
#define Y_RESULT_DECLARE(declaration) export declaration
#endif

Y_RESULT_DECLARE(class) Error {
    int code;
    text message;
};

Y_RESULT_DECLARE(class) Unit {};

Y_RESULT_DECLARE(class) Result<T> {
    private bool succeeded;
    private T payload;
    private Error failure;

    void set_value(T item) {
        payload=item;
        failure.code=0;
        failure.message="";
        succeeded=true;
    }

    void set_error(Error error) {
        failure=error;
        succeeded=false;
    }

    bool is_ok() const {
        return succeeded;
    }

    borrow T value() const {
        return payload;
    }

    Error error() const {
        return failure;
    }
};

Y_RESULT_DECLARE(borrow(value) Result<T>) ok<T>(T value) {
    Result<T> result;
    result.set_value(value);
    return result;
}

Y_RESULT_DECLARE(borrow(message) Result<T>) err_with<T>(int code, text message) {
    Error error;
    error.code=code;
    error.message=message;
    Result<T> result;
    result.set_error(error);
    return result;
}

Y_RESULT_DECLARE(Result<T>) err<T>(int code) {
    return err_with<T>(code, "");
}

Y_RESULT_DECLARE(using) Status = Result<Unit>;

Y_RESULT_DECLARE(Status) success() {
    return ok<Unit>(Unit());
}

Y_RESULT_DECLARE(Status) failure(int code) {
    return err<Unit>(code);
}

Y_RESULT_DECLARE(borrow(message) Status) failure_with(int code, text message) {
    return err_with<Unit>(code, message);
}

#undef Y_RESULT_DECLARE
#endif
