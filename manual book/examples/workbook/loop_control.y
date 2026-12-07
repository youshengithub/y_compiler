
int main() {
    int selected = 0;
    int total = 0;
    int stop = 0;
    for (int n = 0; n < 12; n++) {
        if (n == 9) {
            stop = n;
            break;
        }
        if (n % 2 == 0) {
            continue;
        }
        total += n;
        selected += 1;
    }

    int rounds = 0;
    do {
        rounds += 1;
    } while (rounds < selected);
    outnum(total); out(" ");
    outnum(selected); out(" ");
    outnum(stop); out(" ");
    outnum(rounds); out("\n");
    return 0;
}
