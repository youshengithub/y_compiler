namespace inventory{
    class Account<T:numeric>{
        public T balance(){return value;}
        private T value=2;
        private T data[2]=[3,4];
        private void put(T extra){value+=extra;}
        public void init(T extra=0){this.put(extra);}
        public T update(Account<T> other){this.put(other.value+other.data[1]);return value;}
    };
}
auto left=inventory::Account<real>(1.5);
auto right=inventory::Account<real>(2.5);
outnum(left.update(right));out(32);
outnum(right.balance());out(32);
outnum(inventory::Account<int>().balance());
