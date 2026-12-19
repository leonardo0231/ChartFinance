"""Cost-aware decision mark for this zero-swap experiment."""
from chartfinance.research.simulator import Simulation


class MarkedSimulation(Simulation):
    def portfolio(self):
        account = super().portfolio()
        pos = self.position
        if pos:
            # The last quote in the just-completed interval is already reflected in equity.
            costs = pos["entry_commission"] + pos["volume"]*(self.commission + self.contract*self.slippage)
            account["liquidation_pnl"] = round(account["equity"] - account["cash"] - costs, 8)
        return account
