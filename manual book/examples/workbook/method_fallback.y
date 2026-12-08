class Adjuster {
    int adjust(int input) { return input+10; }
    auto adjust(auto input) { return input+0.25; }
};

int main() {
    auto tool=Adjuster();
    println(tool.adjust(input=2));
    println(tool.adjust(input=1.5));
    return 0;
}
