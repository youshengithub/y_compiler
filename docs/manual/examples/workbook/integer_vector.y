
#include <algorithm.y>
#include <stdio.y>

int main() {
    IntVector values;
    values.init();
    values.push(4); values.push(-2);
    values.push(4); values.push(7);
    values.sort();
    int result[1];
    for (int index = 0; index < values.length(); index++) {
        if (values.at(index, result) == 1) {
            println_int(result[0]);
        }
    }
    println_int(values.find_sorted(4));
    return 0;
}
