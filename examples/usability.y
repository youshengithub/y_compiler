data class User {
    text name;
    int score;
};

int total(int... values) {
    int sum=0;
    for(auto value in values) { sum+=value; }
    return sum;
}

int score(int input) {
    guard(input>=0) else { return 0; }
    guard let ready=option::some(input) else { return 0; }
    return ready;
}

int main() {
    let title="Daily score";
    auto original=User("Lin",score(8));
    let updated=original.copy(score=10);
    int left=1;
    int right=2;
    left,right=right,left;
    println(title);
    println(original);
    println(updated);
    println(f"{left}, {right}");
    auto values=[3,5,7,9,11];
    println(total(...values));
    for(auto index,auto batch in values.chunks(2)) {
        println(f"batch {index}: {len(batch)}");
    }
    return 0;
}
