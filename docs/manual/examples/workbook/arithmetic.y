
int main() {
    int lower = -7 / 3;
    int rest = -7 % 3;
    real ratio = to_real(7) / 2;
    int mask = 0b1010 | 0b0101;
    int mixed = 0xff & 0x0f;
    outnum(lower); out(" ");
    outnum(rest); out("\n");
    outnum(ratio); out("\n");
    outnum(mask); out(" ");
    outnum(mixed); out("\n");
    return 0;
}
