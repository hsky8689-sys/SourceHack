const { Order, Pricer, announce, validate } = require("./lib");

function report(message) {
  console.log(message);
}

function retry(attempts) {
  if (attempts > 0) {
    return retry(attempts - 1);
  }
  return attempts;
}

function process(order) {
  validate(order);
  const pricer = new Pricer(0.1);
  const total = pricer.total(order);
  order.save();
  announce(report);
  retry(3);
  return JSON.stringify({ total });
}

function main() {
  process(new Order(10));
}

main();
