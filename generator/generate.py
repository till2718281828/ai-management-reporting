"""Генератор синтетической главной книги вымышленного завода металлоконструкций.

Все данные вымышлены. Фиксированный seed: результат одинаков на любой машине.
Суммы считаются в копейках (int), чтобы двойная запись сходилась без ошибок округления.

Запуск: python -m generator.generate [папка]   — по умолчанию data/

Пишет в папку выпуск 1, в её подпапку reissue/ — выпуск 2 (перевыпуск за тот же отчётный месяц):
  accounts.csv  — план счетов (РСБУ, упрощённый): code, name, type (balance | pl)
  mapping.csv   — правила разноски ног проводок по статьям P&L: account, side, cost_item, article
  journal.csv   — проводки: entry_id, date, doc, debit, credit, amount, cost_item, description
  budget.csv    — бюджет 2026, утверждённый в декабре 2025: month, article, amount (доходы плюс, расходы минус)
  volumes.csv   — отгрузка в тоннах: month, product, scenario (факт | план), tonnes

Бюджет и тонны считаются отдельным генератором случайных чисел (SEED_PLAN) после проводок: журнал
от них не зависит и совпадает с v2 байт в байт. В выпуске 2 бюджет и тонны те же, что в выпуске 1.

Выпуск 2 — тот же журнал, в который после отправки выпуска 1 попали две правки (REISSUE_*):
поздняя проводка за прошлый месяц с доначислением налога и переклассификация одной проводки
отчётного месяца в другую статью. Причины правок пишет человек — data/reissue/reissue_reasons.csv,
генератор их не создаёт (как и commentary.csv).
"""
from __future__ import annotations

import calendar
import csv
import random
import sys
from pathlib import Path

SEED = 20261009
MONTHS = [(y, m) for y in (2025, 2026) for m in range(1, 13) if (y, m) <= (2026, 9)]

# Сезонность стройки: зимой отгрузки ниже, летом выше.
SEASON = {1: .78, 2: .82, 3: .95, 4: 1.02, 5: 1.08, 6: 1.12,
          7: 1.15, 8: 1.12, 9: 1.08, 10: 1.02, 11: .95, 12: .91}
BASE_REVENUE = 458_000_000_00         # копейки, выручка без НДС в «средний» месяц 2025
PROFIT_TAX = 25                       # %, с 2025 (176-ФЗ от 12.07.2024)
INSURANCE_RATE = 0.30                 # страховые взносы к ФОТ

# Параметры по годам: рост выручки, НДС (%, с 2026 — 22 % по 425-ФЗ от 28.11.2025),
# индексация зарплат и тарифов, амортизация (новое оборудование), проценты по кредиту.
YEAR = {
    2025: {"growth": 1.00, "vat": 20, "indexation": 1.00, "depreciation": 1.00, "interest": 6_500_000_00},
    2026: {"growth": 1.08, "vat": 22, "indexation": 1.07, "depreciation": 1.06, "interest": 8_000_000_00},
}

# Сюжеты для отклонений.
MATERIAL_SHARE = 0.54
MATERIAL_SHARE_SPIKE = {(2026, 7): 0.62}                     # подорожал металлопрокат
REPAIRS_RAMP = {(2026, 3): 1.2, (2026, 4): 1.4, (2026, 5): 1.6, (2026, 6): 1.8,
                (2026, 7): 1.9, (2026, 8): 2.0, (2026, 9): 2.0}  # износ станочного парка
INVENTORY_WRITEOFF = {(2026, 5): 20_000_000_00}               # списание неликвидов

# Перевыпуск. Счёт за электроэнергию августа пришёл после отправки отчёта за сентябрь: расход
# проводится в август, август закрывается заново, налог на прибыль за август пересчитывается.
REISSUE_LATE_MONTH = (2026, 8)
REISSUE_LATE_AMOUNT = 1_875_432_17                            # копейки
# Закупка инструмента в сентябре была учтена как ремонт станков — первая такая проводка месяца
# переносится в прочие производственные расходы.
REISSUE_RECLASS = {"month": "2026-09", "debit": "20", "from": "Ремонты", "to": "Прочие производственные"}
REISSUE_DIR = "reissue"

ACCOUNTS = [
    ("02", "Амортизация основных средств", "balance"),
    ("10", "Материалы", "balance"),
    ("20", "Основное производство", "pl"),
    ("26", "Общехозяйственные расходы", "pl"),
    ("44", "Расходы на продажу", "pl"),
    ("51", "Расчётные счета", "balance"),
    ("60", "Расчёты с поставщиками и подрядчиками", "balance"),
    ("62", "Расчёты с покупателями и заказчиками", "balance"),
    ("66", "Краткосрочные кредиты и займы", "balance"),
    ("68.02", "Налог на добавленную стоимость", "balance"),
    ("68.04", "Налог на прибыль", "balance"),
    ("69", "Страховые взносы", "balance"),
    ("70", "Расчёты с персоналом по оплате труда", "balance"),
    ("76", "Расчёты с разными дебиторами и кредиторами", "balance"),
    ("90.01", "Выручка", "pl"),
    ("90.02", "Себестоимость продаж", "pl"),
    ("90.03", "Налог на добавленную стоимость", "pl"),
    ("90.07", "Расходы на продажу", "pl"),
    ("90.08", "Управленческие расходы", "pl"),
    ("90.09", "Прибыль / убыток от продаж", "pl"),
    ("91.01", "Прочие доходы", "pl"),
    ("91.02", "Прочие расходы", "pl"),
    ("91.09", "Сальдо прочих доходов и расходов", "pl"),
    ("99", "Прибыли и убытки", "pl"),
]

# Бюджет 2026 (утверждён в декабре 2025) и тонны. Допущения бюджета — data/company.md.
SEED_PLAN = 20251215
PLAN_YEAR = 2026
PLAN_GROWTH = 1.10                    # к 2025; факт вышел +8 %
PLAN_INDEXATION = 1.07
PLAN_REPAIRS = 7_300_000_00 * 1.05    # уровень 2025 с индексацией, износ парка в бюджет не заложен
PLAN_INTEREST = 8_000_000_00
# Вид продукции: доля в тоннах, выручка на тонну 2025 (₽); в 2026 цены выше на 5 %.
PRODUCTS = [("Каркасы зданий", 0.60, 200_000), ("Опоры", 0.25, 180_000), ("Ёмкости", 0.15, 245_000)]
PRICE_GROWTH = {2025: 1.00, 2026: 1.05}

TECH = "тех"  # техническая нога: закрытие счетов, в статьи P&L не попадает
MAPPING = [
    ("90.01", "C", "", "Выручка"),
    ("90.03", "D", "", "Выручка"),
    ("20", "D", "Материалы", "Материалы"),
    ("20", "D", "ФОТ", "Персонал производства"),
    ("20", "D", "Страховые взносы", "Персонал производства"),
    ("20", "D", "Энергия", "Энергия"),
    ("20", "D", "Ремонты", "Ремонты"),
    ("20", "D", "Прочие производственные", "Прочие производственные"),
    ("20", "D", "Амортизация", "Амортизация"),
    ("26", "D", "ФОТ", "Управленческие расходы"),
    ("26", "D", "Страховые взносы", "Управленческие расходы"),
    ("26", "D", "Аренда", "Управленческие расходы"),
    ("26", "D", "Прочие управленческие", "Управленческие расходы"),
    ("26", "D", "Амортизация", "Амортизация"),
    ("44", "D", "Доставка", "Коммерческие расходы"),
    ("44", "D", "Маркетинг", "Коммерческие расходы"),
    ("91.01", "C", "Проценты к получению", "Проценты"),
    ("91.02", "D", "Проценты к уплате", "Проценты"),
    ("91.01", "C", "Прочие доходы", "Прочие доходы и расходы"),
    ("91.02", "D", "Прочие расходы", "Прочие доходы и расходы"),
    ("91.02", "D", "Списание запасов", "Прочие доходы и расходы"),
    ("99", "D", "Налог на прибыль", "Налог на прибыль"),
    ("99", "C", "Налог на прибыль", "Налог на прибыль"),
    ("20", "C", "", TECH),
    ("26", "C", "", TECH),
    ("44", "C", "", TECH),
    ("90.02", "D", "", TECH),
    ("90.07", "D", "", TECH),
    ("90.08", "D", "", TECH),
    ("90.09", "D", "", TECH),
    ("90.09", "C", "", TECH),
    ("91.09", "D", "", TECH),
    ("91.09", "C", "", TECH),
    ("99", "D", "", TECH),
    ("99", "C", "", TECH),
]


def rub(kop: int) -> str:
    sign, kop = ("-", -kop) if kop < 0 else ("", kop)
    return f"{sign}{kop // 100}.{kop % 100:02d}"


def thousands(kop: float) -> int:
    """Бюджет в целых тысячах рублей (копейки, кратные 100 000)."""
    return int(round(kop / 100_000)) * 100_000


def split(total: int, n: int, rng: random.Random) -> list[int]:
    """Разбить сумму на n положительных частей, сумма частей ровно равна total."""
    weights = [rng.uniform(0.5, 1.5) for _ in range(n)]
    s = sum(weights)
    parts = [int(total * w / s) for w in weights[:-1]]
    parts.append(total - sum(parts))
    return parts


def noise(rng: random.Random, spread: float = 0.05) -> float:
    return rng.uniform(1 - spread, 1 + spread)


class Ledger:
    def __init__(self) -> None:
        self.rows: list[dict] = []
        self.seq: dict[str, int] = {}

    def turnover(self, month: str, debit: str | None = None, credit: str | None = None) -> int:
        """Оборот за месяц ГГГГ-ММ по дебету и/или кредиту счёта."""
        return sum(r["amount"] for r in self.rows if r["date"][:7] == month
                   and (debit is None or r["debit"] == debit) and (credit is None or r["credit"] == credit))

    def payroll(self, date: str, account: str, amount: int, who: str) -> None:
        """Начисление зарплаты и страховых взносов на затратный счёт."""
        self.post(date, "ЗП", account, "70", amount, "ФОТ", f"Начисление зарплаты: {who}")
        self.post(date, "ЗП", account, "69", round(amount * INSURANCE_RATE), "Страховые взносы",
                  f"Страховые взносы: {who}")

    def post(self, date: str, kind: str, debit: str, credit: str, amount: int,
             cost_item: str = "", description: str = "") -> None:
        if amount == 0:
            return
        if amount < 0:
            debit, credit, amount = credit, debit, -amount
        key = f"{kind}-{date[2:4]}"
        self.seq[key] = self.seq.get(key, 0) + 1
        self.rows.append({
            "entry_id": len(self.rows) + 1,
            "date": date,
            "doc": f"{key}-{self.seq[key]:04d}",
            "debit": debit,
            "credit": credit,
            "amount": amount,
            "cost_item": cost_item,
            "description": description,
        })


def month_entries(led: Ledger, y: int, m: int, rng: random.Random) -> None:
    last = calendar.monthrange(y, m)[1]

    def day() -> str:
        return f"{y}-{m:02d}-{rng.randint(1, last):02d}"

    eom = f"{y}-{m:02d}-{last:02d}"
    yp = YEAR[y]

    # Выручка и НДС по счетам-фактурам
    revenue = int(BASE_REVENUE * SEASON[m] * yp["growth"] * noise(rng, 0.03))
    for net in split(revenue, rng.randint(28, 40), rng):
        d = day()
        vat = round(net * yp["vat"] / 100)
        led.post(d, "РН", "62", "90.01", net + vat, "", "Реализация металлоконструкций")
        led.post(d, "РН", "90.03", "68.02", vat, "", "НДС с реализации")

    # Основное производство (20)
    share = MATERIAL_SHARE_SPIKE.get((y, m), MATERIAL_SHARE * noise(rng, 0.02))
    for part in split(int(revenue * share), rng.randint(12, 18), rng):
        led.post(day(), "ТН", "20", "10", part, "Материалы", "Списание металлопроката в производство")
    led.payroll(eom, "20", int(26_000_000_00 * yp["indexation"] + revenue * 0.015), "производственный персонал")
    for part in split(int(revenue * 0.030 * noise(rng)), 2, rng):
        led.post(day(), "ПУ", "20", "60", part, "Энергия", "Электроэнергия и газ")
    repairs = int(7_300_000_00 * REPAIRS_RAMP.get((y, m), 1.0) * noise(rng, 0.08))
    for part in split(repairs, rng.randint(3, 6), rng):
        led.post(day(), "ПУ", "20", "60", part, "Ремонты", "Ремонт станочного оборудования")
    led.post(day(), "ПУ", "20", "60", int(4_500_000_00 * noise(rng, 0.1)), "Прочие производственные",
             "Инструмент, расходники, услуги")
    led.post(eom, "АМ", "20", "02", int(11_500_000_00 * yp["depreciation"]), "Амортизация",
             "Амортизация производственного оборудования")

    # Общехозяйственные (26)
    led.payroll(eom, "26", int(12_000_000_00 * yp["indexation"]), "АУП")
    led.post(day(), "ПУ", "26", "60", int(2_000_000_00 * yp["indexation"]), "Аренда", "Аренда офиса")
    led.post(day(), "ПУ", "26", "60", int(1_800_000_00 * noise(rng, 0.15)), "Прочие управленческие",
             "Связь, ПО, консультации")
    led.post(eom, "АМ", "26", "02", 600_000_00, "Амортизация", "Амортизация офисного имущества")

    # Расходы на продажу (44)
    for part in split(int(revenue * 0.030 * noise(rng)), rng.randint(4, 8), rng):
        led.post(day(), "ПУ", "44", "60", part, "Доставка", "Доставка продукции заказчикам")
    led.post(day(), "ПУ", "44", "60", int(1_000_000_00 * noise(rng, 0.2)), "Маркетинг", "Выставки и реклама")

    # Прочие доходы и расходы (91)
    led.post(day(), "ВБ", "51", "91.01", int(600_000_00 * noise(rng, 0.2)), "Проценты к получению",
             "Проценты на остаток по счёту")
    led.post(eom, "ОП", "91.02", "66", yp["interest"], "Проценты к уплате",
             "Проценты по кредитной линии")
    led.post(day(), "ОП", "91.02", "76", int(1_000_000_00 * noise(rng, 0.3)), "Прочие расходы",
             "Банковские комиссии и прочее")
    if rng.random() < 0.4:
        led.post(day(), "ОП", "76", "91.01", int(rng.uniform(400_000_00, 1_500_000_00)), "Прочие доходы",
                 "Продажа отходов, штрафы к получению")
    if (y, m) in INVENTORY_WRITEOFF:
        led.post(eom, "ОП", "91.02", "10", INVENTORY_WRITEOFF[(y, m)], "Списание запасов",
                 "Списание неликвидного металлопроката по итогам инвентаризации")

    # Закрытие месяца
    def turnover(debit: str | None = None, credit: str | None = None) -> int:
        return led.turnover(eom[:7], debit, credit)

    led.post(eom, "ЗМ", "90.02", "20", turnover(debit="20"), "", "Закрытие счёта 20")
    led.post(eom, "ЗМ", "90.08", "26", turnover(debit="26"), "", "Закрытие счёта 26")
    led.post(eom, "ЗМ", "90.07", "44", turnover(debit="44"), "", "Закрытие счёта 44")
    sales_profit = (turnover(credit="90.01") - turnover(debit="90.03") - turnover(debit="90.02")
                    - turnover(debit="90.07") - turnover(debit="90.08"))
    led.post(eom, "ЗМ", "90.09", "99", sales_profit, "", "Финансовый результат от продаж")
    other = turnover(credit="91.01") - turnover(debit="91.02")
    led.post(eom, "ЗМ", "91.09", "99", other, "", "Сальдо прочих доходов и расходов")
    led.post(eom, "ЗМ", "99", "68.04", round((sales_profit + other) * PROFIT_TAX / 100), "Налог на прибыль",
             "Налог на прибыль за месяц")


def write_csv(path: Path, header: list[str], rows: list) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as f:  # BOM: Excel читает кириллицу
        w = csv.writer(f, lineterminator="\n")
        w.writerow(header)
        w.writerows(rows)


def build_ledger() -> Ledger:
    rng = random.Random(SEED)
    led = Ledger()
    for y, m in MONTHS:
        month_entries(led, y, m, rng)
    return led


def apply_reissue(led: Ledger) -> None:
    """Правки после отправки выпуска 1: поздняя проводка за прошлый месяц и переклассификация."""
    y, m = REISSUE_LATE_MONTH
    eom = f"{y}-{m:02d}-{calendar.monthrange(y, m)[1]:02d}"

    def turnover(debit: str | None = None, credit: str | None = None) -> int:
        return led.turnover(eom[:7], debit, credit)

    base = (turnover(credit="90.01") - turnover(debit="90.03") - turnover(debit="90.02")
            - turnover(debit="90.07") - turnover(debit="90.08")
            + turnover(credit="91.01") - turnover(debit="91.02"))
    late = REISSUE_LATE_AMOUNT
    led.post(eom, "ПУ", "20", "60", late, "Энергия",
             "Электроэнергия за август: счёт поставщика получен после отправки отчёта")
    led.post(eom, "ЗМ", "90.02", "20", late, "", "Доп. закрытие счёта 20 после поздней проводки")
    led.post(eom, "ЗМ", "90.09", "99", -late, "", "Финансовый результат от продаж: поправка")
    tax_delta = round((base - late) * PROFIT_TAX / 100) - round(base * PROFIT_TAX / 100)
    led.post(eom, "ЗМ", "99", "68.04", tax_delta, "Налог на прибыль", "Пересчёт налога на прибыль за месяц")

    rc = REISSUE_RECLASS
    rows = [r for r in led.rows if r["date"][:7] == rc["month"] and r["debit"] == rc["debit"]
            and r["cost_item"] == rc["from"]]
    if len(rows) < 2:
        raise RuntimeError(f"для переклассификации части проводок их нужно не меньше двух, найдено {len(rows)}")
    rows[0]["cost_item"] = rc["to"]
    rows[0]["description"] = "Инструмент для станков (перенесено из ремонтов)"


def build_budget() -> list[list]:
    """Бюджет 2026 по статьям P&L помесячно, в копейках; знак как у ног: доходы плюс, расходы минус."""
    rows = []
    for m in range(1, 13):
        rev = thousands(BASE_REVENUE * SEASON[m] * PLAN_GROWTH)
        lines = {
            "Выручка": rev,
            "Материалы": -thousands(rev * MATERIAL_SHARE),
            "Персонал производства": -thousands((26_000_000_00 * PLAN_INDEXATION + rev * 0.015) * (1 + INSURANCE_RATE)),
            "Энергия": -thousands(rev * 0.030),
            "Ремонты": -thousands(PLAN_REPAIRS),
            "Прочие производственные": -thousands(4_500_000_00),
            "Коммерческие расходы": -thousands(rev * 0.030 + 1_000_000_00),
            "Управленческие расходы": -thousands(12_000_000_00 * PLAN_INDEXATION * (1 + INSURANCE_RATE)
                                                 + 2_000_000_00 * PLAN_INDEXATION + 1_800_000_00),
            "Амортизация": -thousands(11_500_000_00 * YEAR[PLAN_YEAR]["depreciation"] + 600_000_00),
            "Проценты": -thousands(PLAN_INTEREST - 600_000_00),
            "Прочие доходы и расходы": -thousands(1_000_000_00 - 0.4 * 950_000_00),
        }
        lines["Налог на прибыль"] = -thousands(sum(lines.values()) * PROFIT_TAX / 100)
        rows += [[f"{PLAN_YEAR}-{m:02d}", art, amount] for art, amount in lines.items()]
    return rows


def net_revenue(led: Ledger, month: str) -> int:
    return led.turnover(month, credit="90.01") - led.turnover(month, debit="90.03")


def tonnes_by_product(revenue_kop: float, year: int, rng: random.Random | None) -> list[tuple[str, float]]:
    """Разложить выручку на тонны по видам: доли тонн и цены с шумом (факт) или без (план)."""
    shares = [share * (noise(rng, 0.08) if rng else 1) for _, share, _ in PRODUCTS]
    total_share = sum(shares)
    shares = [x / total_share for x in shares]
    prices = [price * PRICE_GROWTH[year] * (noise(rng, 0.03) if rng else 1) for _, _, price in PRODUCTS]
    total_t = revenue_kop / 100 / sum(sh * pr for sh, pr in zip(shares, prices))
    return [(name, round(total_t * sh, 3)) for (name, _, _), sh in zip(PRODUCTS, shares)]


def build_volumes(led: Ledger, budget: list[list]) -> list[list]:
    rng = random.Random(SEED_PLAN)
    rows = []
    for y, m in MONTHS:
        month = f"{y}-{m:02d}"
        for name, t in tonnes_by_product(net_revenue(led, month), y, rng):
            rows.append([month, name, "факт", f"{t:.3f}"])
    plan_rev = {month: amount for month, art, amount in budget if art == "Выручка"}
    for month, rev in plan_rev.items():
        for name, t in tonnes_by_product(rev, PLAN_YEAR, None):
            rows.append([month, name, "план", f"{t:.3f}"])
    return rows


def write_plan(out: Path, budget: list[list], volumes: list[list]) -> None:
    write_csv(out / "budget.csv", ["month", "article", "amount"], [[mo, a, rub(k)] for mo, a, k in budget])
    write_csv(out / "volumes.csv", ["month", "product", "scenario", "tonnes"], volumes)


def write_release(out: Path, led: Ledger) -> None:
    out.mkdir(parents=True, exist_ok=True)
    write_csv(out / "accounts.csv", ["code", "name", "type"], ACCOUNTS)
    write_csv(out / "mapping.csv", ["account", "side", "cost_item", "article"], MAPPING)
    cols = ["entry_id", "date", "doc", "debit", "credit", "amount", "cost_item", "description"]
    write_csv(out / "journal.csv", cols,
              [[r[c] if c != "amount" else rub(r[c]) for c in cols] for r in led.rows])


def generate(out: Path) -> None:
    """Выпуск 1 — в out, выпуск 2 (перевыпуск) — в out/reissue."""
    out = Path(out)
    base = build_ledger()
    write_release(out, base)
    budget = build_budget()
    volumes = build_volumes(base, budget)
    write_plan(out, budget, volumes)
    led = build_ledger()
    apply_reissue(led)
    write_release(out / REISSUE_DIR, led)
    write_plan(out / REISSUE_DIR, budget, volumes)


if __name__ == "__main__":
    generate(Path(sys.argv[1]) if len(sys.argv) > 1 else Path("data"))
