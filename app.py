from flask import Flask, render_template, request, redirect, url_for, flash, session, make_response
import sqlite3, os, csv, io, secrets
from datetime import date
from decimal import Decimal, DecimalException, ROUND_HALF_UP
from functools import wraps
from abc_logic import calculate_abc, money

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.environ.get("ABC_DB_PATH", os.path.join(BASE_DIR, "abc_analysis.db"))
app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY") or secrets.token_hex(32)
MAX_SQLITE_INT = 2**63 - 1
pending_field_errors = {}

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
            return redirect(url_for("index"))
        return fn(*args, **kwargs)
    return wrapped

def cents_from_text(value):
    try:
        amount = Decimal(value.strip().replace(",", "."))
        if not amount.is_finite() or amount < 0:
            raise ValueError("Цена должна быть неотрицательной.")
        if amount > Decimal(MAX_SQLITE_INT) / 100:
            raise ValueError("Цена слишком велика.")
        return int((amount * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    except (DecimalException, AttributeError):
        raise ValueError("Введите корректную цену.")

def iso_date(value):
    try:
        parsed = date.fromisoformat(value)
        if parsed.isoformat() != value:
            raise ValueError()
        return parsed
    except (ValueError, TypeError):
        raise ValueError("Укажите дату в формате ГГГГ-ММ-ДД.")

def period_errors(start, end):
    errors = {}
    for key, value in (("start", start), ("end", end)):
        if value:
            try: iso_date(value)
            except ValueError as exc: errors[key] = str(exc)
    if not errors and start and end and start > end:
        errors["end"] = "Конечная дата не может быть раньше начальной."
    return errors

def quantity_from_text(value):
    try:
        qty = int(value)
        if not 0 < qty <= MAX_SQLITE_INT:
            raise ValueError()
        return qty
    except (ValueError, TypeError):
        raise ValueError("Введите целое положительное количество допустимого размера.")

def check_revenue(db, qty, price):
    total = db.execute("SELECT COALESCE(SUM(quantity*unit_price_cents), 0) FROM sales").fetchone()[0]
    if qty * price > MAX_SQLITE_INT - total:
        raise ValueError("Сумма продаж превышает допустимый размер.")

def form_failure(errors, anchor="data"):
    pending_field_errors[session["csrf_token"]] = errors
    return redirect(url_for("index") + "#" + anchor)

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
    return result, total, summarize(result, total)

def summarize(result, total):
    summary = {g: {"count": 0, "revenue_cents": 0} for g in "ABC"}
    for row in result:
        summary[row["group"]]["count"] += 1
        summary[row["group"]]["revenue_cents"] += row["revenue_cents"]
    for g in "ABC":
        summary[g]["revenue"] = money(summary[g]["revenue_cents"])
        summary[g]["share"] = (f"{(Decimal(summary[g]['revenue_cents'])*100/Decimal(total)).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP):.2f}".replace(".", ",") if total else "—")
    return summary

@app.context_processor
def inject_globals():
    return {"csrf_token": session.get("csrf_token", "")}

@app.route("/")
def index():
    start = request.args.get("start", "").strip()
    end = request.args.get("end", "").strip()
    errors = pending_field_errors.pop(session.get("csrf_token"), {})
    date_errors = period_errors(start, end)
    errors.update(date_errors)
    try:
        a = Decimal(request.args.get("a", "80"))
        b = Decimal(request.args.get("b", "95"))
        if not (Decimal(0) < a < b < Decimal(100)):
            raise ValueError()
    except (DecimalException, ValueError):
        errors["b"] = "Пороги: 0 < A < B < 100. Использованы 80 и 95."
        a, b = Decimal(80), Decimal(95)
    if date_errors:
        results, total, summary = [], 0, summarize([], 0)
    else:
        results, total, summary = get_analysis(start, end, a, b)
    with connect() as db:
        products = db.execute("SELECT id, sku, name FROM products ORDER BY sku").fetchall()
        sales_count = 0 if date_errors else db.execute(
            "SELECT COUNT(*) FROM sales WHERE (? = '' OR sale_date >= ?) AND (? = '' OR sale_date <= ?)",
            (start, start, end, end)
        ).fetchone()[0]
    return render_template("index.html", results=results, total=money(total), total_raw=total,
        summary=summary, products=products, start=start, end=end, a=str(a), b=str(b),
        sales_count=sales_count, errors=errors, invalid_period=bool(date_errors))

@app.post("/products")
@require_csrf
def add_product():
    sku, name = request.form.get("sku", "").strip(), request.form.get("name", "").strip()
    errors = {}
    if not sku or len(sku) > 80: errors["sku"] = "Введите артикул (до 80 символов)."
    if not name or len(name) > 200: errors["name"] = "Введите название (до 200 символов)."
    if errors: return form_failure(errors)
    try:
        with connect() as db:
            db.execute("INSERT INTO products(sku,name) VALUES(?,?)", (sku, name))
        flash("Товар добавлен.", "success")
    except sqlite3.IntegrityError:
        return form_failure({"sku": "Товар с таким артикулом уже существует."})
    return redirect(url_for("index"))

@app.post("/sales")
@require_csrf
def add_sale():
    errors = {}
    try: sale_date = iso_date(request.form.get("sale_date", "").strip()).isoformat()
    except ValueError as exc: errors["sale_date"] = str(exc)
    try: qty = quantity_from_text(request.form.get("quantity", "").strip())
    except ValueError as exc: errors["quantity"] = str(exc)
    try: price = cents_from_text(request.form.get("unit_price", ""))
    except ValueError as exc: errors["unit_price"] = str(exc)
    try:
        pid = int(request.form.get("product_id", ""))
        if not 0 < pid <= MAX_SQLITE_INT: raise ValueError()
        with connect() as db:
            if not db.execute("SELECT 1 FROM products WHERE id=?", (pid,)).fetchone():
                raise ValueError()
    except (ValueError, TypeError):
        errors["product_id"] = "Выберите существующий товар."
    if errors: return form_failure(errors)
    try:
        with connect() as db:
            db.execute("BEGIN IMMEDIATE")
            check_revenue(db, qty, price)
            db.execute("INSERT INTO sales(sale_date,product_id,quantity,unit_price_cents) VALUES(?,?,?,?)",
                       (sale_date, pid, qty, price))
        flash("Продажа добавлена.", "success")
    except ValueError as exc:
        return form_failure({"unit_price": str(exc)})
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
        return form_failure({"file": "Выберите CSV-файл."})
    try:
        content = upload.stream.read().decode("utf-8-sig")
        reader = csv.DictReader(io.StringIO(content))
        required = {"date", "sku", "quantity", "price"}
        if not reader.fieldnames or not required.issubset(set(reader.fieldnames)):
            return form_failure({"file": "В CSV должны быть заголовки: date, sku, quantity, price."})
        errors, added = [], 0
        with connect() as db:
            db.execute("BEGIN IMMEDIATE")
            for line, row in enumerate(reader, start=2):
                try:
                    d = iso_date((row.get("date") or "").strip())
                    sku = (row.get("sku") or "").strip()
                    qty = quantity_from_text((row.get("quantity") or "").strip())
                    price = cents_from_text(row.get("price") or "")
                    if not sku: raise ValueError("не указан артикул")
                    product = db.execute("SELECT id FROM products WHERE sku=?", (sku,)).fetchone()
                    if not product: raise ValueError(f"товар с артикулом {sku} не найден")
                    check_revenue(db, qty, price)
                    db.execute("INSERT INTO sales(sale_date,product_id,quantity,unit_price_cents) VALUES(?,?,?,?)",
                               (d.isoformat(), product["id"], qty, price))
                    added += 1
                except Exception as exc:
                    errors.append(f"Строка {line}: {exc}")
        flash(f"Импортировано строк: {added}.", "success")
        if errors: return form_failure({"file": "Ошибки: " + " | ".join(errors)})
    except UnicodeDecodeError:
        return form_failure({"file": "Файл должен быть в кодировке UTF-8."})
    return redirect(url_for("index"))

def safe_csv_cell(value):
    text = str(value)
    return "'" + text if (text.startswith(("\t", "\r", "\n")) or text.lstrip().startswith(("=", "+", "-", "@"))) else text

@app.get("/export")
def export_csv():
    start, end = request.args.get("start", "").strip(), request.args.get("end", "").strip()
    if period_errors(start, end):
        return redirect(url_for("index", start=start, end=end, a=request.args.get("a", "80"), b=request.args.get("b", "95")) + "#analysis")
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
