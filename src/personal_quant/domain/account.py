"""Decimal cash/position accounting for an offline, cash-long account."""
from dataclasses import dataclass, field
from decimal import Decimal, ROUND_HALF_UP


def D(value) -> Decimal:
    result = Decimal(str(value))
    if not result.is_finite():
        raise ValueError("NON_FINITE_DECIMAL")
    return result


def money(value) -> Decimal:
    return D(value).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


@dataclass
class Lot:
    quantity: int
    sellable_session: int
    cost: Decimal


@dataclass
class Account:
    cash: Decimal
    frozen: Decimal = Decimal("0")
    receivable: Decimal = Decimal("0")
    sale_unsettled: Decimal = Decimal("0")
    positions: dict[str, list[Lot]] = field(default_factory=dict)
    seen_fills: set[str] = field(default_factory=set)

    def __post_init__(self):
        self.cash = money(self.cash)
        if self.cash < 0:
            raise ValueError("NEGATIVE_INITIAL_CASH")

    @property
    def available(self):
        return self.cash - self.frozen

    @property
    def withdrawable(self):
        return max(Decimal("0"), self.available - self.sale_unsettled)

    def quantity(self, instrument):
        return sum(l.quantity for l in self.positions.get(instrument, []))

    def sellable(self, instrument, session):
        return sum(l.quantity for l in self.positions.get(instrument, []) if l.sellable_session <= session)

    def reserve(self, amount):
        amount = money(amount)
        if amount < 0 or amount > self.available:
            raise ValueError("INSUFFICIENT_CASH")
        self.frozen += amount

    def release(self, amount):
        amount = money(amount)
        if amount < 0 or amount > self.frozen:
            raise ValueError("INVALID_RELEASE")
        self.frozen -= amount

    def settle(self):
        self.sale_unsettled = Decimal("0")

    def fill(self, fill_id, instrument, side, quantity, price, fee, session, settlement_days=1):
        """Atomically apply a fill; repeated business keys have no accounting effect."""
        if fill_id in self.seen_fills:
            return False
        if side not in {"BUY", "SELL"} or quantity <= 0 or int(quantity) != quantity:
            raise ValueError("INVALID_FILL")
        price, fee = D(price), money(fee)
        if price <= 0 or fee < 0:
            raise ValueError("INVALID_FILL")
        notional = money(price * quantity)
        if side == "BUY":
            if self.available < notional + fee:
                raise ValueError("INSUFFICIENT_CASH")
            self.cash -= notional + fee
            self.positions.setdefault(instrument, []).append(Lot(quantity, session + settlement_days, notional + fee))
        else:
            if self.sellable(instrument, session) < quantity:
                raise ValueError("INSUFFICIENT_SELLABLE_T1")
            if self.available + notional < fee:
                raise ValueError("INSUFFICIENT_CASH_FOR_FEE")
            remaining = quantity
            for lot in self.positions.get(instrument, []):
                if lot.sellable_session <= session and remaining:
                    taken = min(lot.quantity, remaining)
                    lot.cost = money(lot.cost * (lot.quantity - taken) / lot.quantity)
                    lot.quantity -= taken
                    remaining -= taken
            self.positions[instrument] = [l for l in self.positions[instrument] if l.quantity]
            self.cash += notional - fee
            self.sale_unsettled += notional - fee
        self.seen_fills.add(fill_id)
        return True

    def equity(self, prices):
        return money(self.cash + self.receivable + sum(D(prices[i]) * self.quantity(i) for i in self.positions if self.quantity(i)))
