
int main() {
    auto matrix = [[2, 3], [5, 7], [11, 13]];
    auto second = matrix[1];
    second = [second[1], second[0]];
    matrix[1][0] = 17;

    outnum(len(matrix)); out(" ");
    outnum(len(matrix[0])); out(" ");
    outnum(len(second)); out("\n");
    outnum(second[0]); out(" ");
    outnum(second[1]); out("\n");
    outnum(matrix[1][0]); out(" ");
    outnum(matrix[1][1]); out("\n");
    return 0;
}
