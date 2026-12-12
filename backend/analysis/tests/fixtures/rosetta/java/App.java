package shop;

public class App {
    static void report(String message) {
        System.out.println(message);
    }

    static int retry(int attempts) {
        if (attempts > 0) {
            return retry(attempts - 1);
        }
        return attempts;
    }

    static String process(Order order) {
        Lib.validate(order);
        Pricer pricer = new Pricer(0.1);
        double total = pricer.total(order);
        order.save();
        Lib.announce(App::report);
        retry(3);
        return String.valueOf(total);
    }

    public static void main(String[] args) {
        process(new Order(10));
    }
}
