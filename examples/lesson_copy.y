data class Ticket {
    int id;
    int price;
};
auto first = Ticket(1, 5);
auto next = first.copy(price = 7);
outnum(first.price);
out(32);
outnum(next.price);
