
#include <thread.y>

Semaphore permit;

int execute(int input) {
    if (permit.acquire_for(3000) != 1) {
        return -1;
    }
    return input * 2;
}

int main() {
    if (permit.init(0) != 0) {
        return 1;
    }
    Thread worker;
    worker.init();
    if (worker.start(&execute, 21) != 0) {
        permit.close();
        return 2;
    }
    int answer[1];
    int initial = worker.join_for(answer, 30);
    outnum(initial); out("\n");
    if (permit.release() != 0) { return 3; }
    if (worker.join_for(answer, 3000) != 0) { return 4; }
    permit.close();
    outnum(answer[0]); out("\n");
    return 0;
}
