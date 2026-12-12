package main

import (
	"encoding/json"
	"fmt"
)

func report(message string) {
	fmt.Println(message)
}

func retry(attempts int) int {
	if attempts > 0 {
		return retry(attempts - 1)
	}
	return attempts
}

func process(order *Order) string {
	validate(order)
	pricer := NewPricer(0.1)
	total := pricer.Total(order)
	order.Save()
	announce(report)
	retry(3)
	out, _ := json.Marshal(map[string]float64{"total": total})
	return string(out)
}

func main() {
	process(NewOrder(10))
}
