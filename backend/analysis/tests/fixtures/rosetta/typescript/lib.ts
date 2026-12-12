export function validate(order: Order): void {
  if (order.amount <= 0) {
    throw new Error("empty order");
  }
}

export function announce(callback: (message: string) => void): void {
  callback("processed");
}

export class Pricer {
  constructor(private rate: number) {}

  total(order: Order): number {
    return order.amount - this.discount(order);
  }

  discount(order: Order): number {
    return order.amount * this.rate;
  }
}

export class Order {
  constructor(public amount: number) {}

  save(): boolean {
    return true;
  }
}

export class User {
  save(): boolean {
    return false;
  }
}
