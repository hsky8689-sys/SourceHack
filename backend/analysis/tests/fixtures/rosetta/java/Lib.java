package shop;

import java.util.function.Consumer;

public class Lib {
    static void validate(Order order) {
        if (order.amount <= 0) {
            throw new IllegalArgumentException("empty order");
        }
    }

    static void announce(Consumer<String> callback) {
        callback.accept("processed");
    }
}

class Pricer {
    private final double rate;

    Pricer(double rate) {
        this.rate = rate;
    }

    double total(Order order) {
        return order.amount - this.discount(order);
    }

    double discount(Order order) {
        return order.amount * rate;
    }
}

class Order {
    final double amount;

    Order(double amount) {
        this.amount = amount;
    }

    boolean save() {
        return true;
    }
}

class User {
    boolean save() {
        return false;
    }
}
