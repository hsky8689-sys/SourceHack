def validate(order):
    if order.amount <= 0:
        raise ValueError("empty order")


def announce(callback):
    callback("processed")


class Pricer:
    def __init__(self, rate):
        self.rate = rate

    def total(self, order):
        return order.amount - self.discount(order)

    def discount(self, order):
        return order.amount * self.rate


class Order:
    def __init__(self, amount):
        self.amount = amount

    def save(self):
        return True


class User:
    def save(self):
        return False
