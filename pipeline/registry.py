"""Реестр чисел: единственный источник чисел для отчёта.

Правило: число попадает в отчёт только из реестра, а в реестр — только из расчёта по исходникам.
Отчёт (HTML, Excel) реестр читает и ничего не пересчитывает; проверка сверяет отчёт с реестром,
а реестр — со своим пересчётом из исходников.

Колонки: id, indicator, measure, period, value, unit, source, shown_in, level.
  id      — номер строки выпуска; реестры между собой сверять по ключу (indicator, measure, period)
  measure — значение | изменение | изменение % | рентабельность % | отклонение сверх роста выручки;
            при перевыпуске ещё «было при отправке» и «изменение к отправке» (pipeline/reissue.py)
            с бюджетом (v3): план | отклонение от плана | отклонение от плана %
  unit    — ₽ (рубли с копейками) | % | т (тонны, 3 знака) | ₽/т (рубли на тонну, 2 знака)
  source  — исходники, расчёт из других строк реестра или реестр отправленного выпуска
  shown_in — где число стоит на самом деле, по готовым файлам выпуска (mark_shown_in), через «, »:
            html — выведено числом в отчёте (data-r), chart — по нему построен график отчёта
            (data-rows), xlsx — есть в книге Excel; registry — только в реестре (справочная строка)
  level   — A: пересчитано из первичных данных

Файл — UTF-8 с BOM: так Excel открывает кириллицу двойным щелчком, без мастера импорта.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import NamedTuple

import pandas as pd

from pipeline.build_pl import MANAGEMENT_LINES

SOURCE = "journal.csv × mapping.csv"
DERIVED = "расчёт из значений реестра"
PLAN_SOURCE = "budget.csv"
TONNES_SOURCE = "volumes.csv"
DIGITS = {"₽": 2, "%": 1, "т": 3, "₽/т": 2}
TONNES = "Отгрузка, т"
REVENUE_PER_TONNE = "Выручка на тонну"
COST_PER_TONNE = "Себестоимость на тонну"
PRODUCTION_COSTS = ["Материалы", "Персонал производства", "Энергия", "Ремонты", "Прочие производственные"]
MARGIN_LINES = ["Валовая прибыль", "EBITDA", "Прибыль от продаж", "Чистая прибыль"]
COST_ARTICLES = [name for name, kind in MANAGEMENT_LINES
                 if kind == "article" and name not in ("Выручка", "Налог на прибыль")]


class Periods(NamedTuple):
    """Метки периодов отчёта и месяцы, из которых они складываются."""
    month: str
    month_ly: str
    ytd: str
    ytd_ly: str
    months: dict[str, list[str]]


def periods(mgmt: pd.DataFrame) -> Periods:
    """Отчётный месяц, тот же месяц прошлого года, нарастающие итоги текущего и прошлого года."""
    month = max(mgmt.columns)
    year, mm = int(month[:4]), int(month[5:])
    ytd = [f"{year}-{m:02d}" for m in range(1, mm + 1)]
    ytd_ly = [f"{year - 1}-{m:02d}" for m in range(1, mm + 1)]
    missing = [m for m in ytd + ytd_ly if m not in mgmt.columns]
    if missing:
        raise ValueError(f"для сравнения с прошлым годом нет данных за месяцы: {', '.join(missing)}")
    month_ly, label_ytd, label_ytd_ly = f"{year - 1}-{mm:02d}", f"{mm}М{year}", f"{mm}М{year - 1}"
    return Periods(month, month_ly, label_ytd, label_ytd_ly,
                   {month: [month], month_ly: [month_ly], label_ytd: ytd, label_ytd_ly: ytd_ly})


def change_pct(cur: float, base: float) -> float | None:
    """Изменение в % к модулю базы: рост убытка — минус, рост прибыли — плюс. Нулевая база — нет числа."""
    return None if base == 0 else (cur - base) / abs(base) * 100


def tonnes_indicator(product: str | None) -> str:
    return TONNES if product is None else f"{TONNES} · {product}"


def build_registry(mgmt: pd.DataFrame, plan: pd.DataFrame | None = None,
                   volumes: pd.DataFrame | None = None) -> pd.DataFrame:
    """Реестр: помесячные значения (для Excel) и показатели отчёта (для HTML).

    Отклонение статьи затрат сверх роста выручки = факт − база × (выручка факта / выручка базы).
    Минус — затраты выросли быстрее выручки. Формулы показателей описаны и в docs/methodology.md —
    по ним работает независимая проверка.

    plan — бюджет в форме P&L (plan_pl), volumes — тонны (load_volumes). Их строки дописываются
    в конец реестра, чтобы id строк выпуска без плана не сдвинулись: на них ссылаются протоколы v1–v2.
    """
    rows: list[tuple] = []

    def add(indicator: str, measure: str, period: str, value: float | None, unit: str, source: str) -> None:
        if value is None:
            return
        rows.append((indicator, measure, period, round(float(value), DIGITS[unit]), unit, source))

    per = periods(mgmt)
    for line, _ in MANAGEMENT_LINES:
        for month in mgmt.columns:
            add(line, "значение", month, mgmt.at[line, month], "₽", SOURCE)

    values = {label: mgmt[months].sum(axis=1) for label, months in per.months.items()}
    comparisons = [(per.month, per.month_ly), (per.ytd, per.ytd_ly)]

    for line, _ in MANAGEMENT_LINES:
        for label in (per.ytd, per.ytd_ly):
            add(line, "значение", label, values[label][line], "₽", SOURCE)
        for cur, base in comparisons:
            label = f"{cur} к {base}"
            add(line, "изменение", label, values[cur][line] - values[base][line], "₽", DERIVED)
            add(line, "изменение %", label, change_pct(values[cur][line], values[base][line]), "%", DERIVED)

    for line in MARGIN_LINES:
        for label in (per.month, per.month_ly, per.ytd, per.ytd_ly):
            revenue = values[label]["Выручка"]
            add(line, "рентабельность %", label,
                None if revenue == 0 else values[label][line] / revenue * 100, "%", DERIVED)

    for cur, base in comparisons:
        if values[base]["Выручка"] == 0:
            continue
        scale = values[cur]["Выручка"] / values[base]["Выручка"]
        for article in COST_ARTICLES:
            add(article, "отклонение сверх роста выручки", f"{cur} к {base}",
                values[cur][article] - values[base][article] * scale, "₽", DERIVED)

    if plan is not None:
        _add_plan(add, per, values, plan)
    if volumes is not None:
        _add_tonnes(add, per, mgmt, values, plan, volumes)

    df = pd.DataFrame(rows, columns=["indicator", "measure", "period", "value", "unit", "source"])
    df.insert(0, "id", [f"R{i:04d}" for i in range(1, len(df) + 1)])
    df["shown_in"] = ""  # заполняет mark_shown_in по готовым файлам выпуска
    df["level"] = "A"
    return df


def _plan_deviations(add, indicator: str, label: str, fact: float, planned: float, unit: str) -> None:
    add(indicator, "отклонение от плана", label, fact - planned, unit, DERIVED)
    add(indicator, "отклонение от плана %", label, change_pct(fact, planned), "%", DERIVED)


def _add_plan(add, per: Periods, values: dict, plan: pd.DataFrame) -> None:
    """План по строкам P&L за месяцы года до отчётного и нарастающим итогом; отклонения факта от плана."""
    ytd_months = per.months[per.ytd]
    missing = [m for m in ytd_months if m not in plan.columns]
    if missing:
        raise ValueError(f"в бюджете нет месяцев: {', '.join(missing)}")
    planned = {per.month: plan[per.month], per.ytd: plan[ytd_months].sum(axis=1)}
    for line, _ in MANAGEMENT_LINES:
        for month in ytd_months:
            add(line, "план", month, plan.at[line, month], "₽", PLAN_SOURCE)
        add(line, "план", per.ytd, planned[per.ytd][line], "₽", PLAN_SOURCE)
        for label in (per.month, per.ytd):
            _plan_deviations(add, line, label, values[label][line], planned[label][line], "₽")


def _add_tonnes(add, per: Periods, mgmt: pd.DataFrame, values: dict, plan: pd.DataFrame | None,
                volumes: pd.DataFrame) -> None:
    """Тонны по заводу и видам продукции, рубли на тонну — факт, прошлый год, план."""
    products = sorted(volumes["product"].unique(), key=list(volumes["product"].drop_duplicates()).index)
    fact = volumes[volumes["scenario"] == "факт"]
    planned = volumes[volumes["scenario"] == "план"]
    ytd_months = per.months[per.ytd]

    def by_month(df: pd.DataFrame, product: str | None) -> pd.Series:
        df = df if product is None else df[df["product"] == product]
        return df.groupby("month")["tonnes"].sum().round(3)

    fact_tonnes, plan_tonnes = {}, {}
    for product in [None] + products:
        name = tonnes_indicator(product)
        fm, pm = by_month(fact, product), by_month(planned, product)
        for month in mgmt.columns:
            add(name, "значение", month, fm.get(month, 0.0), "т", TONNES_SOURCE)
        sums = {label: sum(fm.get(m, 0.0) for m in months) for label, months in per.months.items()}
        for label in (per.ytd, per.ytd_ly):
            add(name, "значение", label, sums[label], "т", TONNES_SOURCE)
        for cur, base in ((per.month, per.month_ly), (per.ytd, per.ytd_ly)):
            label = f"{cur} к {base}"
            add(name, "изменение", label, sums[cur] - sums[base], "т", DERIVED)
            add(name, "изменение %", label, change_pct(sums[cur], sums[base]), "%", DERIVED)
        if len(pm):
            for month in ytd_months:
                add(name, "план", month, pm.get(month, 0.0), "т", TONNES_SOURCE)
            plan_sums = {per.month: pm.get(per.month, 0.0), per.ytd: sum(pm.get(m, 0.0) for m in ytd_months)}
            add(name, "план", per.ytd, plan_sums[per.ytd], "т", TONNES_SOURCE)
            for label in (per.month, per.ytd):
                _plan_deviations(add, name, label, sums[label], plan_sums[label], "т")
        if product is None:
            fact_tonnes = {label: round(v, 3) for label, v in sums.items()}
            plan_tonnes = {label: round(v, 3) for label, v in plan_sums.items()} if len(pm) else {}

    def per_tonne(rub: dict, tonnes: dict) -> dict:
        return {label: (round(rub[label], 2) / tonnes[label] if tonnes.get(label) else None) for label in rub}

    cost = {label: -sum(values[label][a] for a in PRODUCTION_COSTS) for label in values}
    revenue = {label: values[label]["Выручка"] for label in values}
    plan_rub = {}
    if plan is not None and plan_tonnes:
        sel = {per.month: plan[per.month], per.ytd: plan[ytd_months].sum(axis=1)}
        plan_rub = {REVENUE_PER_TONNE: {k: v["Выручка"] for k, v in sel.items()},
                    COST_PER_TONNE: {k: -sum(v[a] for a in PRODUCTION_COSTS) for k, v in sel.items()}}
    for name, rub in ((REVENUE_PER_TONNE, revenue), (COST_PER_TONNE, cost)):
        fact_pt = per_tonne(rub, fact_tonnes)
        for label in (per.month, per.month_ly, per.ytd, per.ytd_ly):
            add(name, "значение", label, fact_pt[label], "₽/т", DERIVED)
        for cur, base in ((per.month, per.month_ly), (per.ytd, per.ytd_ly)):
            if fact_pt[cur] is None or fact_pt[base] is None:
                continue
            label = f"{cur} к {base}"
            add(name, "изменение", label, round(fact_pt[cur], 2) - round(fact_pt[base], 2), "₽/т", DERIVED)
            add(name, "изменение %", label, change_pct(round(fact_pt[cur], 2), round(fact_pt[base], 2)), "%", DERIVED)
        if name in plan_rub:
            plan_pt = per_tonne(plan_rub[name], plan_tonnes)
            for label in (per.month, per.ytd):
                if plan_pt[label] is None or fact_pt[label] is None:
                    continue
                add(name, "план", label, plan_pt[label], "₽/т", DERIVED)
                _plan_deviations(add, name, label, round(fact_pt[label], 2), round(plan_pt[label], 2), "₽/т")


def mark_shown_in(registry: pd.DataFrame, page: str, book_ids: set[str]) -> pd.DataFrame:
    """shown_in по факту: id из разметки отчёта (data-r, data-rows графика) и из книги Excel."""
    html_ids = set(re.findall(r'data-r="([^"]*)"', page))
    chart_ids = set(" ".join(re.findall(r'data-rows="([^"]*)"', page)).split())

    def where(rid: str) -> str:
        tokens = [name for name, ids in (("html", html_ids), ("chart", chart_ids), ("xlsx", book_ids))
                  if rid in ids]
        return ", ".join(tokens) or "registry"

    registry = registry.copy()
    registry["shown_in"] = registry["id"].map(where)
    return registry


def write_registry(out_dir: Path, registry: pd.DataFrame) -> None:
    registry.to_csv(Path(out_dir) / "registry.csv", index=False, encoding="utf-8-sig", lineterminator="\n")
