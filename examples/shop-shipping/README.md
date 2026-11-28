# shop-shipping: a handoff that overtakes another

Two domains, composed (ADR-0026). The shop asks shipping to ship a placed order (`ship_it`) and to
stop the shipment of a cancelled one (`stop_it`). Each handoff is sent from the shop's outbox
after its command. Nothing makes them arrive in the order they were sent.

```text
toprope-harness --composition examples/shop-shipping/shop-shipping.composition.yaml --explore-handoffs
```

finds, as a shortest flow:

```text
[handoff-refused] shop: place_order O-1 → shop: cancel_order O-1 → shipping: cancel_shipment SH-O-1
```

The cancel reaches shipping before the request it cancels. Shipping refuses it, since the
shipment does not exist yet, and the shipment is then requested for a cancelled order. Each
domain passes its own harness. Only exploring them together shows this (ADR-0061 §3).
