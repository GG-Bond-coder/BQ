from dataclasses import dataclass
from decimal import Decimal, ROUND_FLOOR, ROUND_CEILING, ROUND_HALF_UP

from personal_quant.domain.account import D, money


@dataclass(frozen=True)
class InstrumentRules:
    product: str
    lot_size: int = 100
    tick_size: Decimal = Decimal("0.01")
    settlement_days: int = 1
    # Daily price-limit percentage used only when a bar omits upper/lower.
    # Configs that require explicit exchange limits keep the default strict mode.
    limit_pct: Decimal = Decimal("0.10")

    @classmethod
    def from_config(cls, config, instrument, trade_date=None):
        instruments = config.get("instruments", {})
        if instrument not in instruments:
            raise ValueError("UNCONFIGURED_INSTRUMENT")
        values = dict(config.get("rules", {}))
        values.update(instruments[instrument])
        # Dated overrides are explicit, ordered by their effective date.
        versions = values.pop("versions", [])
        eligible = [v for v in versions if trade_date and v["effective_from"] <= trade_date and (not v.get("effective_to") or trade_date <= v["effective_to"])]
        if versions and not eligible:
            raise ValueError("NO_EFFECTIVE_RULE")
        if eligible:
            values.update(max(eligible, key=lambda v: v["effective_from"]))
        product = values.get("product")
        if product not in {"stock", "etf"}:
            raise ValueError("UNSUPPORTED_PRODUCT")
        lot, tick, settlement = int(values.get("lot_size", 100)), D(values.get("tick_size", ".01")), int(values.get("settlement_days", 1))
        limit_pct = D(values.get("limit_pct", ".10"))
        if lot <= 0 or tick <= 0 or settlement < 0 or not (0 <= limit_pct <= Decimal(".5")):
            raise ValueError("INVALID_RULE")
        if product == "stock" and settlement < 1:
            raise ValueError("STOCK_REQUIRES_T1")
        if trade_date and ((values.get("listing_date") and trade_date < values["listing_date"]) or (values.get("delisting_date") and trade_date > values["delisting_date"])):
            raise ValueError("NOT_LISTED")
        return cls(product, lot, tick, settlement, limit_pct)

    def rounded_price(self, price, side):
        direction = ROUND_FLOOR if side == "BUY" else ROUND_CEILING
        return (D(price) / self.tick_size).to_integral_value(rounding=direction) * self.tick_size

    def rounded_fill_price(self, price, side):
        """Adverse tick rounding for simulated fills: buys pay up, sells receive down."""
        direction = ROUND_CEILING if side == "BUY" else ROUND_FLOOR
        return (D(price) / self.tick_size).to_integral_value(rounding=direction) * self.tick_size

    def price_limits(self, preclose, is_st: bool = False):
        """Infer daily upper/lower limits when the data source omits them.

        This is an explicit opt-in (``rules.price_limit_mode = "infer"``).
        Stock ST names use 5%, other configured products use ``limit_pct``.
        ``limit_pct = 0`` means the instrument has no daily price limit.
        """
        preclose = D(preclose)
        if preclose <= 0:
            raise ValueError("INVALID_PRECLOSE")
        pct = Decimal(".05") if is_st and self.product == "stock" else self.limit_pct
        if pct <= 0:
            return None
        upper = (preclose * (1 + pct)).quantize(self.tick_size, rounding=ROUND_HALF_UP)
        lower = (preclose * (1 - pct)).quantize(self.tick_size, rounding=ROUND_HALF_UP)
        return upper, lower

    def validate(self, side, quantity, price, sellable=0):
        if side not in {"BUY", "SELL"}:
            return "INVALID_SIDE"
        if not isinstance(quantity, int) or quantity <= 0:
            return "INVALID_QUANTITY"
        price = D(price)
        if price <= 0 or price % self.tick_size:
            return "INVALID_TICK"
        if side == "BUY" and quantity % self.lot_size:
            return "INVALID_BUY_LOT"
        if side == "SELL":
            if quantity > sellable:
                return "INSUFFICIENT_SELLABLE_T1"
            if quantity % self.lot_size and quantity != sellable:
                return "ODD_LOT_MUST_CLEAR"
        return None


@dataclass
class FeeSchedule:
    fixed: Decimal = Decimal("0")
    commission_rate: Decimal = Decimal("0")
    minimum: Decimal = Decimal("0")
    stamp_tax_rate: Decimal = Decimal("0")
    transfer_rate: Decimal = Decimal("0")
    charge_unit: str = "order"

    @classmethod
    def from_config(cls, config, trade_date=None, product="stock"):
        values = dict(config.get("fees", {}))
        versions = values.pop("versions", [])
        eligible = [v for v in versions if trade_date and v["effective_from"] <= trade_date and (not v.get("effective_to") or trade_date <= v["effective_to"])]
        if versions and not eligible:
            raise ValueError("NO_EFFECTIVE_FEE")
        if eligible:
            values.update(max(eligible, key=lambda v: v["effective_from"]))
        values.update(values.get("products", {}).get(product, {}))
        fields = {key: D(values.get(key, "0")) for key in ("fixed", "commission_rate", "minimum", "stamp_tax_rate", "transfer_rate")}
        if any(value < 0 for value in fields.values()):
            raise ValueError("NEGATIVE_FEE")
        unit = values.get("charge_unit", "order")
        if unit not in {"order", "fill"}:
            raise ValueError("INVALID_FEE_UNIT")
        return cls(**fields, charge_unit=unit)

    def commission(self, notional):
        return money(self.fixed + max(self.minimum, D(notional) * self.commission_rate)) if notional else Decimal("0")

    def incremental(self, side, notional, previous_notional=Decimal("0")):
        """Minimum commission accumulates per order or applies to each fill."""
        notional, previous_notional = D(notional), D(previous_notional)
        if notional < 0 or previous_notional < 0:
            raise ValueError("NEGATIVE_NOTIONAL")
        commission = self.commission(notional) if self.charge_unit == "fill" else self.commission(notional + previous_notional) - self.commission(previous_notional)
        return money(commission + notional * (self.transfer_rate + (self.stamp_tax_rate if side == "SELL" else Decimal("0"))))
