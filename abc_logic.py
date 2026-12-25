from decimal import Decimal, ROUND_HALF_UP

def money(cents):
    return f"{Decimal(cents) / Decimal(100):,.2f}".replace(",", " ").replace(".", ",")

def calculate_abc(rows, a_limit=80, b_limit=95):
    total = sum(int(r["revenue_cents"]) for r in rows)
    if total == 0:
        return [], 0
    ordered = sorted(rows, key=lambda r: (-int(r["revenue_cents"]), r["sku"]))
    cumulative = 0
    result = []
    for row in ordered:
        revenue = int(row["revenue_cents"])
        share = Decimal(revenue) * 100 / Decimal(total)
        before = Decimal(cumulative) * 100 / Decimal(total)
        if revenue == 0:
            group = "C"
        elif before < Decimal(str(a_limit)):
            group = "A"
        elif before < Decimal(str(b_limit)):
            group = "B"
        else:
            group = "C"
        cumulative += revenue
        result.append({
            "sku": row["sku"], "name": row["name"], "revenue_cents": revenue,
            "revenue": money(revenue),
            "share": f"{share.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP):.2f}".replace(".", ","),
            "cumulative": f"{(Decimal(cumulative)*100/Decimal(total)).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP):.2f}".replace(".", ","),
            "group": group,
            "cum_value": float(Decimal(cumulative)*100/Decimal(total))
        })
    return result, total
