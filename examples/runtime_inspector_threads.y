#include <thread.y>

Semaphore relay_ready;
relay_ready.init(0);

int update_total(int input) {
    int total = input + 7;
    total += 1; // Break here and pin total before stepping over the next two lines.
    total += 1;
    return total;
}

int worker(int input) {
    int delivered = update_total(input);
    return delivered;
}

int relay(int input) {
    int child = thread_start(&worker, input);
    int result[1];
    relay_ready.release();
    thread_join(child, result);
    return result[0];
}

int parent = thread_start(&relay, 42);
relay_ready.acquire();
int result[1];
thread_join(parent, result);
println(result[0]);
