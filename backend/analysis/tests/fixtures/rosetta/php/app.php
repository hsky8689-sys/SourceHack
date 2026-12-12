<?php

require_once __DIR__ . '/lib.php';

function report($message)
{
    echo $message;
}

function retry($attempts)
{
    if ($attempts > 0) {
        return retry($attempts - 1);
    }
    return $attempts;
}

function process(Order $order)
{
    validate($order);
    $pricer = new Pricer(0.1);
    $total = $pricer->total($order);
    $order->save();
    announce('report');
    retry(3);
    return json_encode(['total' => $total]);
}

function main()
{
    process(new Order(10));
}

main();
