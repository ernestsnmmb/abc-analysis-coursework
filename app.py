from flask import Flask, render_template, request, redirect, url_for, flash, session, make_response
import sqlite3, os, csv, io, secrets
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from functools import wraps
from abc_logic import calculate_abc, money

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.environ.get("ABC_DB_PATH", os.path.join(BASE_DIR, "abc_analysis.db"))
app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY") or secrets.token_hex(32)

def connect():
    db = sqlite3.connect(DB_PATH)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    return db

def init_db():
    with connect() as db:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS products (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            sku TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS sales (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            sale_date TEXT NOT NULL,
            product_id INTEGER NOT NULL REFERENCES products(id),
            quantity INTEGER NOT NULL CHECK(quantity > 0),
            unit_price_cents INTEGER NOT NULL CHECK(unit_price_cents >= 0)
        );
        """)

@app.before_request
def csrf_setup():
    if "csrf_token" not in session:
        session["csrf_token"] = secrets.token_hex(24)

def valid_csrf():
    return secrets.compare_digest(
        str(request.form.get("csrf_token", "")),
        str(session.get("csrf_token", ""))
    )

def require_csrf(fn):
    @wraps(fn)
    def wrapped(*args, **kwargs):
        if request.method == "POST" and not valid_csrf():
            flash("Форма устарела. Обновите страницу и повторите действие.", "error")
            return redirect(request.referrer or url_for("index"))
        return fn(*args, **kwargs)
    return wrapped

def cents_from_text(value):
    try:
        amount = Decimal(value.strip().replace(",", "."))
    except (InvalidOperation, AttributeError):
        raise ValueError("Введите корректную цену.")
    if not amount.is_finite() or amount < 0:
        raise ValueError("Цена должна быть неотрицательной.")
    return int((amount * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))

def get_analysis(start="", end="", a_limit=80, b_limit=95):
    where, params = [], []
    if start:
        where.append("s.sale_date >= ?"); params.append(start)
    if end:
        where.append("s.sale_date <= ?"); params.append(end)
    clause = ("WHERE " + " AND ".join(where)) if where else ""
    with connect() as db:
        rows = db.execute(f"""
            SELECT p.sku, p.name,
                   COALESCE(SUM(s.quantity * s.unit_price_cents), 0) AS revenue_cents
            FROM products p
            LEFT JOIN sales s ON s.product_id = p.id
                {"AND " + " AND ".join(
                    (["s.sale_date >= ?"] if start else []) +
                    (["s.sale_date <= ?"] if end else [])
                ) if (start or end) else ""}
            GROUP BY p.id, p.sku, p.name
        """, params).fetchall()
    result, total = calculate_abc(rows, a_limit, b_limit)
    summary = {g: {"count": 0, "revenue_cents": 0} for g in "ABC"}
    for row in result:
        summary[row["group"]]["count"] += 1
        summary[row["group"]]["revenue_cents"] += row["revenue_cents"]
    for g in "ABC":
        summary[g]["revenue"] = money(summary[g]["revenue_cents"])
        summary[g]["share"] = (f"{(Decimal(summary[g]['revenue_cents'])*100/Decimal(total)).quantize(Decimal('0.01')):.2f}".replace(".", ",") if total else "—")
    return result, total, summary

@app.context_processor
def inject_globals():
    return {"csrf_token": session.get("csrf_token", "")}

@app.route("/")
def index():
    start = request.args.get("start", "").strip()
    end = request.args.get("end", "").strip()
    try:
        a = Decimal(request.args.get("a", "80"))
        b = Decimal(request.args.get("b", "95"))
        if not (Decimal(0) < a < b < Decimal(100)):
            raise ValueError()
    except Exception:
        flash("Пороги должны удовлетворять условию 0 < A < B < 100. Использованы 80 и 95.", "error")
        a, b = Decimal(80), Decimal(95)
    results, total, summary = get_analysis(start, end, a, b)
    with connect() as db:
        products = db.execute("SELECT id, sku, name FROM products ORDER BY sku").fetchall()
        sales_count = db.execute(
            "SELECT COUNT(*) FROM sales WHERE (? = '' OR sale_date >= ?) AND (? = '' OR sale_date <= ?)",
            (start, start, end, end)
        ).fetchone()[0]
    return render_template("index.html", results=results, total=money(total), total_raw=total,
        summary=summary, products=products, start=start, end=end, a=str(a), b=str(b),
        sales_count=sales_count, chart_max=max([r["cum_value"] for r in results], default=100))

@app.post("/products")
@require_csrf
def add_product():
    sku, name = request.form.get("sku", "").strip(), request.form.get("name", "").strip()
    if not sku or not name:
        flash("Артикул и название товара обязательны.", "error")
    else:
        try:
            with connect() as db:
                db.execute("INSERT INTO products(sku,name) VALUES(?,?)", (sku, name))
            flash("Товар добавлен.", "success")
        except sqlite3.IntegrityError:
            flash("Товар с таким артикулом уже существует.", "error")
    return redirect(url_for("index"))

@app.post("/sales")
@require_csrf
def add_sale():
    sale_date = request.form.get("sale_date", "").strip()
    product_id = request.form.get("product_id", "").strip()
    quantity = request.form.get("quantity", "").strip()
    try:
        date.fromisoformat(sale_date)
        pid, qty = int(product_id), int(quantity)
        if qty <= 0: raise ValueError("Количество должно быть целым числом больше нуля.")
        price = cents_from_text(request.form.get("unit_price", ""))
        with connect() as db:
            if not db.execute("SELECT 1 FROM products WHERE id=?", (pid,)).fetchone():
                raise ValueError("Выберите существующий товар.")
            db.execute("INSERT INTO sales(sale_date,product_id,quantity,unit_price_cents) VALUES(?,?,?,?)",
                       (sale_date, pid, qty, price))
        flash("Продажа добавлена.", "success")
    except (ValueError, TypeError) as e:
        flash("Проверьте дату, товар, количество и цену. " + (str(e)), "error")
    except sqlite3.Error:
        flash("Не удалось сохранить продажу.", "error")
    return redirect(url_for("index"))

@app.get("/csv-template")
def csv_template():
    data = "date,sku,quantity,price\n2026-01-15,SKU-001,2,150.00\n"
    response = make_response(data)
    response.headers["Content-Type"] = "text/csv; charset=utf-8"
    response.headers["Content-Disposition"] = "attachment; filename=sales_template.csv"
    return response

@app.post("/import")
@require_csrf
def import_csv():
    upload = request.files.get("file")
    if not upload or not upload.filename.lower().endswith(".csv"):
        flash("Выберите CSV-файл.", "error"); return redirect(url_for("index"))
    try:
        content = upload.stream.read().decode("utf-8-sig")
        reader = csv.DictReader(io.StringIO(content))
        required = {"date", "sku", "quantity", "price"}
        if not reader.fieldnames or not required.issubset(set(reader.fieldnames)):
            flash("В CSV должны быть заголовки: date, sku, quantity, price.", "error")
            return redirect(url_for("index"))
        errors, added = [], 0
        with connect() as db:
            for line, row in enumerate(reader, start=2):
                try:
                    d = date.fromisoformat((row.get("date") or "").strip())
                    sku = (row.get("sku") or "").strip()
                    qty = int((row.get("quantity") or "").strip())
                    price = cents_from_text(row.get("price") or "")
                    if not sku: raise ValueError("не указан артикул")
                    if qty <= 0: raise ValueError("количество должно быть целым числом > 0")
                    product = db.execute("SELECT id FROM products WHERE sku=?", (sku,)).fetchone()
                    if not product: raise ValueError(f"товар с артикулом {sku} не найден")
                    db.execute("INSERT INTO sales(sale_date,product_id,quantity,unit_price_cents) VALUES(?,?,?,?)",
                               (d.isoformat(), product["id"], qty, price))
                    added += 1
                except Exception as exc:
                    errors.append(f"Строка {line}: {exc}")
        flash(f"Импортировано строк: {added}.", "success")
        if errors: flash("Ошибки: " + " | ".join(errors), "error")
    except UnicodeDecodeError:
        flash("Файл должен быть в кодировке UTF-8.", "error")
    return redirect(url_for("index"))

def safe_csv_cell(value):
    text = str(value)
    return "'" + text if text.startswith(("=", "+", "-", "@", "\t", "\r")) else text

@app.get("/export")
def export_csv():
    start, end = request.args.get("start", ""), request.args.get("end", "")
    try:
        a, b = Decimal(request.args.get("a", "80")), Decimal(request.args.get("b", "95"))
        if not (0 < a < b < 100): raise ValueError()
    except Exception:
        a, b = Decimal(80), Decimal(95)
    rows, _, _ = get_analysis(start, end, a, b)
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["Артикул", "Название", "Выручка", "Доля, %", "Накопленная доля, %", "Группа"])
    for r in rows:
        writer.writerow([safe_csv_cell(r["sku"]), safe_csv_cell(r["name"]), r["revenue"],
                         r["share"], r["cumulative"], r["group"]])
    response = make_response("\ufeff" + output.getvalue())
    response.headers["Content-Type"] = "text/csv; charset=utf-8"
    response.headers["Content-Disposition"] = "attachment; filename=abc_analysis.csv"
    return response

@app.get("/settings")
def settings():
    return redirect(url_for("index") + "#settings")

if __name__ == "__main__":
    init_db()
    app.run(host="127.0.0.1", port=5000, debug=False)
