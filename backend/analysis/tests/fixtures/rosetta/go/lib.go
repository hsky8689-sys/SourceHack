package main

import "errors"

func validate(order *Order) error {
	if order.Amount <= 0 {
		return errors.New("empty order")
	}
	return nil
}

func announce(callback func(string)) {
	callback("processed")
}

type Pricer struct {
	rate float64
}

func NewPricer(rate float64) *Pricer {
	return &Pricer{rate: rate}
}

func (p *Pricer) Total(order *Order) float64 {
	return order.Amount - p.Discount(order)
}

func (p *Pricer) Discount(order *Order) float64 {
	return order.Amount * p.rate
}

type Order struct {
	Amount float64
}

func NewOrder(amount float64) *Order {
	return &Order{Amount: amount}
}

func (o *Order) Save() bool {
	return true
}

type User struct{}

func (u *User) Save() bool {
	return false
}
