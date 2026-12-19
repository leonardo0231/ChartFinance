"""Make a fixed-scale monthly comparison from the audited exit ledgers."""
from pathlib import Path
import csv


def render(monthly):
    svg = ['<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1050 868" role="img">',
           '<title>V3 and V4 results by exit month at 0.10 lots</title>',
           '<rect width="1050" height="868" fill="#fafbf8"/>',
           '<g font-family="Segoe UI,Arial,sans-serif" fill="#173441">']

    def label(x, y, s, size=14, anchor="start", weight=400):
        svg.append(f'<text x="{x}" y="{y}" font-size="{size}" text-anchor="{anchor}" font-weight="{weight}">{s}</text>')

    label(28, 40, "XAUUSD M15   /   Monthly comparison", 24, weight=600)
    label(28, 68, "Historical spread  ·  0.10 lots  ·  Stop moves to entry at 1R  ·  Shaded rows show the July restart", 15)
    label(28, 106, "Exit month", weight=600)
    for x, name in [(207, "Fills"), (347, "Reached 1R"), (835, "V3 USD"), (985, "V4 USD")]:
        label(x, 106, name, anchor="middle", weight=600)
    for x in (207, 347):
        label(x, 127, "V3  /  V4", 12, "middle")
    for x, color, name in [(457, "#648299", "V3"), (530, "#007568", "V4")]:
        svg.append(f'<rect x="{x}" y="96" width="19" height="9" fill="{color}"/>')
        label(x+25, 106, name)
    svg.append('<rect x="0" y="590" width="1050" height="210" fill="#e7efed"/>')
    for i, r in enumerate(monthly):
        y = 135 + 35*i
        if i in (0, 7, 13):
            svg.append(f'<path d="M28 {y}H1020" stroke="#adc0c1"/>')
        label(28, y+23, r["month"])
        label(207, y+23, f'{r["v3_fills"]}  /  {r["v4_fills"]}', anchor="middle")
        pct = [100 * int(r[k+"_first_R"]) / int(r[k+"_fills"]) for k in ("v3", "v4")]
        label(347, y+23, f"{pct[0]:.0f}%  /  {pct[1]:.0f}%", anchor="middle")
        for j, (key, color) in enumerate((("v3", "#648299"), ("v4", "#007568"))):
            value = float(r[key+"_usd"])
            width = value * .041
            svg.append(f'<rect x="{500+min(width, 0)}" y="{y+7+j*12}" width="{abs(width)}" height="9" fill="{color}"/>')
            label(872+j*143, y+23, f"{value:+,.2f}", 14, "end")
    svg.append('<path d="M500 135V800" stroke="#74929a"/>')
    label(28, 837, "Bars show monthly net USD on a shared scale. December 2026 ends on the 15th. Fills are grouped by exit month.")
    svg.append("</g></svg>")
    return "\n".join(svg)


if __name__ == "__main__":
    root = Path(__file__).resolve().parent
    with (root / "monthly.csv").open(encoding="utf8") as f:
        (root / "monthly.svg").write_text(render(csv.DictReader(f)), encoding="utf8")
