from dataclasses import dataclass
from typing import List, Tuple

@dataclass
class Market:
    id: str
    question: str
    slug: str
    category: str
    active: bool
    volume: float
    outcomes: List[str]
    liquidity: float = 0.0
    start_date: str = ""
    end_date: str = ""
    outcome_prices: List[float] = None
    clob_token_ids: List[str] = None

    def __post_init__(self):
        if self.outcome_prices is None:
            self.outcome_prices = []
        if self.clob_token_ids is None:
            self.clob_token_ids = []

    @property
    def yes_price(self) -> float | None:
        """Market-implied YES probability (Polymarket outcomePrice for the YES outcome)."""
        for name, price in zip(self.outcomes, self.outcome_prices):
            if isinstance(name, str) and name.strip().lower() == "yes":
                return price
        if self.outcome_prices and len(self.outcome_prices) >= 1:
            return self.outcome_prices[0]
        return None

@dataclass
class OrderBook:
    market_id: str
    bids: List[Tuple[float, float]]
    asks: List[Tuple[float, float]]

@dataclass
class Trade:
    id: str
    market_id: str
    price: float
    size: float
    side: str
    timestamp: str

@dataclass
class MarketHistoryPoint:
    timestamp: int
    price: float
    volume: float
