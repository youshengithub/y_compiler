
#include <csv.y>
#include <stdio.y>

int main() {
    CsvReader reader;
    reader.init();
    auto path = "fixtures/checklist.csv";
    if (reader.open_with_bom(path, len(path)-1) != 0) {
        return 2;
    }
    defer reader.close();

    int value[128];
    int length[1];
    int row = 1;
    int column = 0;
    int status = reader.next(value, len(value), length);
    while (status == CSV_FIELD) {
        outnum(row); out(":");
        outnum(column); out(" [");
        print_str(value, length[0]); out("]\n");
        if (reader.row_ended() != 0) {
            row += 1;
            column = 0;
        } else {
            column += 1;
        }
        status = reader.next(value, len(value), length);
    }
    return (status == CSV_EOF) ? 0 : 3;
}
