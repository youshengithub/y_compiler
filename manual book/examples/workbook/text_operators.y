int main() {
    text fruit = "青梨";
    auto label = "你好，" + fruit;
    println(label);
    println(label[-1]);
    println(label[3:]);
    println(label[::2]);
    println(label[::-1]);

    auto previous = label;
    label += "!";
    println(previous);
    println(label);
    return 0;
}
