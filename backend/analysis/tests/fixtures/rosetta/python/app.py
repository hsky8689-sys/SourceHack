import json

from lib import Order, Pricer, announce, validate


def report(message):
    print(message)


def retry(attempts):
    if attempts > 0:
        return retry(attempts - 1)
    return attempts


def process(order):
    validate(order)
    pricer = Pricer(0.1)
    total = pricer.total(order)
    order.save()
    announce(report)
    retry(3)
    return json.dumps({"total": total})


def main():
    process(Order(10))


if __name__ == "__main__":
    main()
