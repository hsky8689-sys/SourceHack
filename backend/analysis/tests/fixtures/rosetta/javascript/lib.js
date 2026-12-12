function validate(order) {
  if (order.amount <= 0) {
    throw new Error("empty order");
  }
}

function announce(callback) {
  callback("processed");
}

class Pricer {
  constructor(rate) {
    this.rate = rate;
  }

  total(order) {
    return order.amount - this.discount(order);
  }

  discount(order) {
    return order.amount * this.rate;
  }
}

class Order {
  constructor(amount) {
    this.amount = amount;
  }

  save() {
    return true;
  }
}

class User {
  save() {
    return false;
  }
}

module.exports = { Order, Pricer, User, announce, validate };
