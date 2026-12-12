import { Order, Pricer, announce, validate } from "./lib";

function report(message: string): void {
  console.log(message);
}

function retry(attempts: number): number {
  if (attempts > 0) {
    return retry(attempts - 1);
  }
  return attempts;
}

export function process(order: Order): string {
  validate(order);
  const pricer = new Pricer(0.1);
  const total = pricer.total(order);
  order.save();
  announce(report);
  retry(3);
  return JSON.stringify({ total });
}

function main(): void {
  process(new Order(10));
}

main();
