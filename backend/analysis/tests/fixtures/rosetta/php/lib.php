<?php

function validate(Order $order)
{
    if ($order->amount <= 0) {
        throw new InvalidArgumentException('empty order');
    }
}

function announce(callable $callback)
{
    $callback('processed');
}

class Pricer
{
    private $rate;

    public function __construct($rate)
    {
        $this->rate = $rate;
    }

    public function total(Order $order)
    {
        return $order->amount - $this->discount($order);
    }

    public function discount(Order $order)
    {
        return $order->amount * $this->rate;
    }
}

class Order
{
    public $amount;

    public function __construct($amount)
    {
        $this->amount = $amount;
    }

    public function save()
    {
        return true;
    }
}

class User
{
    public function save()
    {
        return false;
    }
}
