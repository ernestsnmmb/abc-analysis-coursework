from app import init_db, connect
from datetime import date
from decimal import Decimal

def main():
    init_db()
    products = [
        ("SKU-001","Бумага офисная"),("SKU-002","Картридж лазерный"),
        ("SKU-003","Ручка шариковая"),("SKU-004","Папка-регистратор"),
        ("SKU-005","Блокнот А5"),("SKU-006","Маркер перманентный"),
        ("SKU-007","Степлер"),("SKU-008","Скобы для степлера"),
        ("SKU-009","Клей-карандаш"),("SKU-010","Ножницы"),
        ("SKU-011","Линейка"),("SKU-012","Корректор"),
        ("SKU-013","Стикеры"),("SKU-014","Конверты"),("SKU-015","Папка-уголок")
    ]
    # Количество и цена в копейках для трёх учебных месяцев.
    revenue = [1800000,1250000,980000,760000,610000,430000,310000,220000,160000,110000,80000,50000,30000,10000,0]
    with connect() as db:
        for sku,name in products:
            db.execute("INSERT OR IGNORE INTO products(sku,name) VALUES(?,?)",(sku,name))
        exists = db.execute("SELECT COUNT(*) FROM sales").fetchone()[0]
        if exists == 0:
            for i,(sku,_) in enumerate(products):
                if revenue[i] <= 0: continue
                pid = db.execute("SELECT id FROM products WHERE sku=?",(sku,)).fetchone()["id"]
                # Одна запись в каждом из трёх месяцев; сумма выручки по товару равна заданной.
                parts = [revenue[i]//3, revenue[i]//3, revenue[i]-2*(revenue[i]//3)]
                for month, cents in enumerate(parts, start=1):
                    db.execute("INSERT INTO sales(sale_date,product_id,quantity,unit_price_cents) VALUES(?,?,?,?)",
                               (f"2026-{month:02d}-15",pid,1,cents))
    print("Демонстрационные данные готовы (повторный запуск не создаёт дубликаты).")

if __name__ == "__main__":
    main()
