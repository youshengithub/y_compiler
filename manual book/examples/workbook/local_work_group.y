
#include <thread_group.y>
#include <process.y>

int square(int value) {
    return value * value;
}

int main() {
    ThreadGroup group;
    group.init();
    for (int i = 1; i <= 4; i++) {
        if (group.start(&square, i) < 0) {
            group.wait();
            group.clear();
            return 1;
        }
    }
    if (group.wait_for(3000) != 0) {
        group.wait();
        group.clear();
        return 2;
    }

    int result[1];
    int total = 0;
    for (int index = 0; index < group.size(); index++) {
        if (group.result(index, result) != 0) {
            group.clear();
            return 3;
        }
        total += result[0];
    }
    group.clear();
    outnum(total); out("\n");
    return 0;
}
