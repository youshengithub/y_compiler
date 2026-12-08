#include <thread.y>

int add_charge(int order, int charge) {
    int total = order;
    total += charge; // Set a breakpoint here to compare values across a step.
    return total; // Set a breakpoint here to inspect both worker threads.
}

int process_order(int order) {
    int charges[4] = [2, 7, 5, 9];
    return add_charge(order, charges[1]);
}

int first = thread_start(&process_order, 42);
int second = thread_start(&process_order, 70);
int result[1];
thread_join(first, result);
println(result[0]);
thread_join(second, result);
println(result[0]);
