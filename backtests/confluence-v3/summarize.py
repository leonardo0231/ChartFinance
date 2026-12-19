"""Pool closed trades from independent runs and visualize monthly realized results."""
import csv
import json
from pathlib import Path
from statistics import mean

HERE = Path(__file__).resolve().parent
YEARS = ("2025", "2026")


def read(path):
    with path.open(encoding="utf8") as f:
        return list(csv.DictReader(f))


def summarize(root=HERE):
    reports = [json.loads((root / year / "results.json").read_text()) for year in YEARS]
    assert reports[0]["source_sha256"] == reports[1]["source_sha256"]
    rows = []
    for name in reports[0]["runs"]:
        runs = [r["runs"][name] for r in reports]
        trades = [t for year, run in zip(YEARS, runs) if run["trade_count"]
                  for t in read(root / year / (name + ".csv"))]
        pnl = [float(t["pnl"]) for t in trades]
        gains = sum(x for x in pnl if x > 0)
        losses = -sum(x for x in pnl if x < 0)
        normalized = [float(t["pnl"]) / (10 * abs(float(t["fill"])-float(t["sl"]))) for t in trades]
        assert all(not run["open_position"] for run in runs)
        assert abs(sum(pnl) - sum(run["net_return"] for run in runs)) < .01
        rows.append(dict(run=name, plans=sum(r["plans"] for r in runs), trades=len(pnl),
                         wins=sum(x>0 for x in pnl), net_usd=round(sum(pnl), 2),
                         mean_usd=round(mean(pnl), 2) if pnl else None,
                         mean_R=round(mean(normalized), 4) if pnl else None,
                         profit_factor=round(gains/losses, 4) if losses else None,
                         worst_period_drawdown_pct=round(max(r["max_drawdown_pct"] for r in runs), 2)))
    with (root / "summary.csv").open("w", encoding="utf8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=rows[0])
        w.writeheader()
        w.writerows(rows)


def chart():
    months = [r for y in YEARS for r in read(HERE / y / "v3_monthly.csv")]
    svg = ['<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1110 434" role="img">',
           '<title>V3 monthly net results in dollars by exit month</title>',
           '<rect width="1110" height="434" fill="#fafaf7"/>',
           '<g font-family="Segoe UI, Arial, sans-serif" fill="#172e3b">',
           '<text x="32" y="40" font-size="24" font-weight="600">V3 monthly profit and loss</text>',
           '<text x="32" y="68" font-size="15">USD at 0.10 lots · default research exits · December 2026 through the 15th</text>']
    for tick in range(-1000, 5000, 1000):
        y = 305 - tick * .04
        stroke = "#809197" if tick == 0 else "#dde2e2"
        svg.append(f'<path d="M90 {y}H1080" stroke="{stroke}"/><text x="80" y="{y+5}" text-anchor="end" font-size="13">{tick:,}</text>')
    for i, row in enumerate(months):
        x, v = 116 + 52*i, float(row["net_usd"])
        h = abs(v) * .04
        y = 305 - h if v > 0 else 305
        color = "#08776e" if v > 0 else "#b84326"
        month = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()[int(row["exit_month"][-2:])-1]
        label_y = y-7 if v>0 else y+h+16
        svg.append(f'<g text-anchor="middle" font-size="13"><rect x="{x-16}" y="{y}" width="32" height="{h}" fill="{color}">'
                   f'<title>{row["exit_month"]} · {row["trades"]} trades · USD {v:,.2f}</title></rect>'
                   f'<text x="{x}" y="{label_y}" fill="{color}">{v:+,.0f}</text>'
                   f'<text x="{x}" y="393">{month}</text></g>')
    svg.extend(['<path d="M454 90V423" stroke="#9aa8ae" stroke-dasharray="4 4"/>',
                '<text x="244" y="418">2025</text><text x="738" y="418">2026</text></g></svg>'])
    (HERE / "monthly.svg").write_text("\n".join(svg), encoding="utf8")


if __name__ == "__main__":
    summarize()
    chart()
