
#include cpp <string>

extern cpp ptr create() as new std::string;
extern cpp void append(ptr self, char value)
    as method std::string::push_back;
extern cpp u64 length(ptr self)
    as const_method std::string::size;
extern cpp void dispose(ptr self) as delete std::string;

int main() {
    auto handle = create();
    if (handle == 0) {
        return 2;
    }
    defer dispose(handle);
    append(handle, 'Y');
    append(handle, '1');
    outnum(length(handle)); out("\n");
    return 0;
}
