import std.bytes as bytes;
import std.result as result;

class ExitInformation {
    int status;
    int timed_out;
    int stdout_size;
    int stderr_size;
    int stdout_overflow;
    int stderr_overflow;
};

int launch(const text arguments[], int timeout_ms, bytes::Span output, bytes::Span errors,
           ref ExitInformation information) {
    asm("HOST process_run\n");
    return EAX;
}

/// A captured process exit status with two owned byte buffers.
export class Completed {
    private bytes::Buffer output;
    private bytes::Buffer errors;
    private ExitInformation info;

    result::Status capture(const text arguments[], int timeout_ms, int limit) {
        if(len(arguments)<1 || len(arguments)>256 || timeout_ms<1 || timeout_ms>2147483647
           || limit<0 || limit>bytes::max_size()) {
            return result::failure_with(-1, "invalid subprocess arguments, timeout, or capture limit");
        }
        auto next=this.capture_fresh(arguments,timeout_ms,limit)?;
        this.close();
        output=next.output;
        errors=next.errors;
        info=next.info;
        return result::success();
    }

    private result::Result<Completed> capture_fresh(const text arguments[], int timeout_ms, int limit) {
        using auto next=Completed();
        next.fill_capture(arguments,timeout_ms,limit)?;
        return move(next);
    }

    private result::Status fill_capture(const text arguments[], int timeout_ms, int limit) {
        output=bytes::allocate(limit)?;
        errors=bytes::allocate(limit)?;
        if(launch(arguments,timeout_ms,output.view(),errors.view(),&info)!=0) {
            return result::failure_with(-1, "could not start or capture the child process");
        }
        return result::success();
    }

    int status() const { return info.status; }
    bool timed_out() const { return info.timed_out!=0; }
    bool stdout_truncated() const { return info.stdout_overflow!=0; }
    bool stderr_truncated() const { return info.stderr_overflow!=0; }
    borrow result::Result<bytes::Span> stdout() const { return output.view().slice(0,info.stdout_size); }
    borrow result::Result<bytes::Span> stderr() const { return errors.view().slice(0,info.stderr_size); }

    void close() {
        output.close();
        errors.close();
        info=ExitInformation();
    }
};

/// Run an executable with the supplied arguments and capture both streams.
export result::Result<Completed> run(const text argv[], int timeout_ms=30000, int capture_limit=1048576) {
    using auto completed=Completed();
    completed.capture(argv,timeout_ms,capture_limit)?;
    return move(completed);
}
