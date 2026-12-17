"""Excel-книга output/report.xlsx: P&L на формулах поверх проводок и маппинга.

Книга считает сама: лист «Ноги» разворачивает каждую проводку в дебетовую и кредитовую ногу, статья
подтягивается формулой из листа «Маппинг», P&L — SUMIFS по статье и месяцу. Финансист может
поменять правило в маппинге и увидеть, как изменится P&L. Тест пересчитывает книгу LibreOffice
и сверяет P&L с реестром до копейки.

Тексты из данных, начинающиеся с «=», пишутся строкой, а не формулой (защита от формул-инъекций).

С бюджетом и тоннами — листы «План» (SUMIFS по листу «Бюджет», копии budget.csv) и «Тонны»
(SUMIFS по листу «Отгрузка», копии volumes.csv), устроенные так же, как «P&L».

При перевыпуске второй лист — «Изменения»: было, стало, изменение (рубли с копейками, из реестра)
и причина; в последней колонке — id строк реестра, из которых взяты числа.
"""
from __future__ import annotations

from datetime import date
from pathlib import Path

import pandas as pd
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

from pipeline.build_pl import MANAGEMENT_LINES
from pipeline.reissue import DELTA, WAS, shown_changes

BOLD = Font(bold=True)
SUBTOTAL_FILL = PatternFill("solid", fgColor="EEF1F6")
MONEY = '#,##0.00;[Red]-#,##0.00'
TONNES_FORMAT = '#,##0.000'
TONNES_LINE = "Отгрузка, т"
PER_TONNE = ("Выручка на тонну", "Себестоимость на тонну")

HOW_TO_READ = [
    "Как читать книгу",
    "",
    "P&L — управленческий P&L по месяцам, рубли. Каждая ячейка статьи — формула SUMIFS по листу «Ноги»;",
    "промежуточные итоги — суммы статей выше. Числа совпадают с реестром чисел выпуска (registry.csv).",
    "Ноги — каждая проводка развёрнута на дебетовую (минус) и кредитовую (плюс) ногу; статья P&L",
    "подтягивается формулой из листа «Маппинг» по ключу «счёт|сторона|статья затрат».",
    "Проводки — исходная главная книга (journal.csv), как есть.",
    "Маппинг — правила разноски (mapping.csv); «тех» — закрытие счетов, в P&L не попадает.",
    "",
    "Данные вымышлены: демо-пример на синтетической главной книге.",
]
HOW_TO_READ_PLAN = [
    "План — бюджет года в форме P&L по месяцам, рубли: SUMIFS по листу «Бюджет» (budget.csv), итоги — суммы статей.",
    "Тонны — отгрузка по видам продукции по месяцам, факт и план: SUMIFS по листу «Отгрузка» (volumes.csv).",
]
HOW_TO_READ_REISSUE = [
    "Изменения — отчёт перевыпущен: какие числа изменились относительно отправленного выпуска,",
    "было / стало / изменение в рублях и причина (по статье её дал владелец статьи).",
]
CHANGES_COLUMNS = {  # заголовок колонки листа «Изменения» → ширина
    "Показатель": 26,
    "Период": 10,
    "Было при отправке, ₽": 20,
    "Стало, ₽": 20,
    "Изменение, ₽": 18,
    "Причина": 90,
    "Кто дал причину": 20,
    "Строки реестра (было · стало · изменение)": 40,
}
CHANGES_HEADER = list(CHANGES_COLUMNS)


def _text(cell, value) -> None:
    """Записать строку как текст, даже если она начинается с «=»."""
    cell.value = value
    if isinstance(value, str):
        cell.data_type = "s"


def _month_date(month: str) -> date:
    return date(int(month[:4]), int(month[5:7]), 1)


def changes_table(registry: pd.DataFrame, changes: pd.DataFrame) -> list[dict]:
    """Строки листа «Изменения»: числа и их id — из реестра."""
    rows = {(i, m, p): (rid, v) for rid, i, m, p, v in
            zip(registry["id"], registry["indicator"], registry["measure"], registry["period"], registry["value"])}
    table = []
    for r in shown_changes(changes).itertuples(index=False):
        was, now, delta = (rows[(r.indicator, m, r.period)] for m in (WAS, "значение", DELTA))
        why = r.cause if r.primary else f"Из-за изменения: {r.basis}."
        table.append({"indicator": r.indicator, "period": r.period, "was": was, "now": now, "delta": delta,
                      "why": why, "owner": r.owner})
    return table


def book_registry_ids(registry: pd.DataFrame, changes: pd.DataFrame | None) -> set[str]:
    """id строк реестра, числа которых есть в книге: помесячный P&L и лист «Изменения»."""
    # Рубли на тонну за отчётный месяц имеют метку месяца, но в книге их нет: книга — помесячные суммы.
    monthly = registry[registry["measure"].isin(["значение", "план"])
                       & registry["period"].str.fullmatch(r"\d{4}-\d{2}")
                       & ~registry["indicator"].isin(PER_TONNE)]
    ids = set(monthly["id"])
    if changes is not None:
        for row in changes_table(registry, changes):
            ids |= {row["was"][0], row["now"][0], row["delta"][0]}
    return ids


def _changes_sheet(ws, registry: pd.DataFrame, changes: pd.DataFrame) -> None:
    ws.append(CHANGES_HEADER)
    for r, row in enumerate(changes_table(registry, changes), 2):
        _text(ws.cell(r, 1), row["indicator"])
        _text(ws.cell(r, 2), row["period"])
        for c, key in ((3, "was"), (4, "now"), (5, "delta")):
            ws.cell(r, c, float(row[key][1])).number_format = MONEY
        _text(ws.cell(r, 6), row["why"])
        _text(ws.cell(r, 7), row["owner"])
        _text(ws.cell(r, 8), " · ".join(row[k][0] for k in ("was", "now", "delta")))
    for k, width in enumerate(CHANGES_COLUMNS.values(), 1):
        ws.column_dimensions[get_column_letter(k)].width = width
    for cell in ws[1]:
        cell.font = BOLD
    ws.freeze_panes = "A2"


def _header_months(ws, row: int, months: list[str]) -> None:
    for j, month in enumerate(months, 2):
        cell = ws.cell(row, j, _month_date(month))
        cell.number_format = "yyyy-mm"
        cell.font = BOLD


def _budget_sheets(wb, budget: pd.DataFrame) -> None:
    """Лист «Бюджет» — budget.csv как есть; лист «План» — P&L бюджета на формулах SUMIFS."""
    plan = wb.create_sheet("План")
    src = wb.create_sheet("Бюджет")
    src.append(["Месяц", "Статья P&L", "Сумма"])
    for r, row in enumerate(budget.itertuples(index=False), 2):
        src.cell(r, 1, _month_date(row.month)).number_format = "yyyy-mm"
        _text(src.cell(r, 2), row.article)
        src.cell(r, 3, float(row.amount)).number_format = MONEY
    last = len(budget) + 1
    months = sorted(budget["month"].unique())
    plan["A1"] = "План: бюджет года в форме управленческого P&L, руб."
    plan["A1"].font = Font(bold=True, size=13)
    plan.cell(3, 1, "Статья").font = BOLD
    _header_months(plan, 3, months)
    article_rows: list[int] = []
    for i, (line, kind) in enumerate(MANAGEMENT_LINES, 4):
        _text(plan.cell(i, 1), line)
        for j in range(2, len(months) + 2):
            col = get_column_letter(j)
            if kind == "article":
                formula = f"=SUMIFS(Бюджет!$C$2:$C${last},Бюджет!$B$2:$B${last},$A{i},Бюджет!$A$2:$A${last},{col}$3)"
            else:
                formula = "=" + "+".join(f"{col}{a}" for a in article_rows)
            plan.cell(i, j, formula).number_format = MONEY
        if kind == "article":
            article_rows.append(i)
        else:
            for j in range(1, len(months) + 2):
                plan.cell(i, j).font = BOLD
                plan.cell(i, j).fill = SUBTOTAL_FILL
    plan.column_dimensions["A"].width = 28
    for j in range(2, len(months) + 2):
        plan.column_dimensions[get_column_letter(j)].width = 17
    plan.freeze_panes = "B4"
    for k, wdt in enumerate([10, 26, 18], 1):
        src.column_dimensions[get_column_letter(k)].width = wdt
    for cell in src[1]:
        cell.font = BOLD
    src.freeze_panes = "A2"


def _tonnes_sheets(wb, volumes: pd.DataFrame) -> None:
    """Лист «Отгрузка» — volumes.csv как есть; лист «Тонны» — факт и план по видам на формулах SUMIFS.

    В колонке A — имя строки реестра: «Отгрузка, т» (завод) и «Отгрузка, т · <вид>».
    """
    ws = wb.create_sheet("Тонны")
    src = wb.create_sheet("Отгрузка")
    src.append(["Месяц", "Вид продукции", "Сценарий", "Тонны"])
    for r, row in enumerate(volumes.itertuples(index=False), 2):
        src.cell(r, 1, _month_date(row.month)).number_format = "yyyy-mm"
        _text(src.cell(r, 2), row.product)
        _text(src.cell(r, 3), row.scenario)
        src.cell(r, 4, float(row.tonnes)).number_format = TONNES_FORMAT
    last = len(volumes) + 1
    products = list(dict.fromkeys(volumes["product"]))
    ws["A1"] = "Отгрузка, тонны: факт и план по видам продукции"
    ws["A1"].font = Font(bold=True, size=13)
    row = 3
    width = 0
    for scenario, title in (("факт", "Факт"), ("план", "План")):
        months = sorted(volumes.loc[volumes["scenario"] == scenario, "month"].unique())
        width = max(width, len(months))
        ws.cell(row, 1, title).font = BOLD
        _header_months(ws, row, months)
        total_row = row + 1
        _text(ws.cell(total_row, 1), TONNES_LINE)
        for k, product in enumerate(products, 1):
            _text(ws.cell(total_row + k, 1), f"{TONNES_LINE} · {product}")
        for j in range(2, len(months) + 2):
            col = get_column_letter(j)
            for k in range(1, len(products) + 1):
                r = total_row + k
                ws.cell(r, j, f'=SUMIFS(Отгрузка!$D$2:$D${last},Отгрузка!$B$2:$B${last},"{products[k - 1]}",'
                              f'Отгрузка!$C$2:$C${last},"{scenario}",Отгрузка!$A$2:$A${last},{col}${row})'
                        ).number_format = TONNES_FORMAT
            cell = ws.cell(total_row, j, f"=SUM({col}{total_row + 1}:{col}{total_row + len(products)})")
            cell.number_format = TONNES_FORMAT
            cell.font = BOLD
            cell.fill = SUBTOTAL_FILL
        ws.cell(total_row, 1).font = BOLD
        ws.cell(total_row, 1).fill = SUBTOTAL_FILL
        row = total_row + len(products) + 2
    ws.column_dimensions["A"].width = 32
    for j in range(2, width + 2):
        ws.column_dimensions[get_column_letter(j)].width = 12
    for k, wdt in enumerate([10, 20, 10, 12], 1):
        src.column_dimensions[get_column_letter(k)].width = wdt
    for cell in src[1]:
        cell.font = BOLD
    src.freeze_panes = "A2"


def render_xlsx(out_dir: Path, data_dir: Path, months: list[str], registry: pd.DataFrame | None = None,
                changes: pd.DataFrame | None = None) -> Path:
    """registry и changes — только при перевыпуске: для листа «Изменения»."""
    journal = pd.read_csv(Path(data_dir) / "journal.csv", dtype=str, keep_default_na=False, encoding="utf-8-sig")
    mapping = pd.read_csv(Path(data_dir) / "mapping.csv", dtype=str, keep_default_na=False, encoding="utf-8-sig")

    wb = Workbook()
    how = wb.active
    how.title = "Как читать"
    reissue = changes is not None and registry is not None
    budget_path, volumes_path = Path(data_dir) / "budget.csv", Path(data_dir) / "volumes.csv"
    budget = pd.read_csv(budget_path, dtype=str, encoding="utf-8-sig") if budget_path.exists() else None
    volumes = pd.read_csv(volumes_path, dtype=str, encoding="utf-8-sig") if volumes_path.exists() else None
    extra = HOW_TO_READ_PLAN if budget is not None or volumes is not None else []
    lines = HOW_TO_READ[:2] + (HOW_TO_READ_REISSUE if reissue else []) + HOW_TO_READ[2:8] + extra + HOW_TO_READ[8:]
    for i, line in enumerate(lines, 1):
        _text(how.cell(i, 1), line)
    how["A1"].font = Font(bold=True, size=14)
    how.column_dimensions["A"].width = 110

    if reissue:
        _changes_sheet(wb.create_sheet("Изменения"), registry, changes)
    pl = wb.create_sheet("P&L")
    legs = wb.create_sheet("Ноги")
    src = wb.create_sheet("Проводки")
    mp = wb.create_sheet("Маппинг")

    # Маппинг: правила + ключ
    mp.append(["Счёт", "Сторона", "Статья затрат", "Статья P&L", "Ключ"])
    for r, row in enumerate(mapping.itertuples(index=False), 2):
        for c, v in enumerate([row.account, row.side, row.cost_item, row.article], 1):
            _text(mp.cell(r, c), v)
        mp.cell(r, 5, f'=A{r}&"|"&B{r}&"|"&C{r}')
    last_mp = len(mapping) + 1

    # Проводки: как в journal.csv
    src.append(["№", "Дата", "Документ", "Дт", "Кт", "Сумма", "Статья затрат", "Содержание"])
    for r, row in enumerate(journal.itertuples(index=False), 2):
        src.cell(r, 1, int(row.entry_id))
        src.cell(r, 2, date.fromisoformat(row.date)).number_format = "yyyy-mm-dd"
        for c, v in [(3, row.doc), (4, row.debit), (5, row.credit), (7, row.cost_item), (8, row.description)]:
            _text(src.cell(r, c), v)
        src.cell(r, 6, float(row.amount)).number_format = MONEY

    # Ноги: две на проводку
    legs.append(["Месяц", "Счёт", "Сторона", "Статья затрат", "Статья P&L", "Сумма со знаком", "№ проводки"])
    r = 2
    for row in journal.itertuples(index=False):
        amount = float(row.amount)
        for account, side, signed in [(row.debit, "D", -amount), (row.credit, "C", amount)]:
            legs.cell(r, 1, _month_date(row.date[:7])).number_format = "yyyy-mm"
            _text(legs.cell(r, 2), account)
            _text(legs.cell(r, 3), side)
            _text(legs.cell(r, 4), row.cost_item)
            legs.cell(r, 5, f'=IFERROR(INDEX(Маппинг!$D$2:$D${last_mp},'
                            f'MATCH(B{r}&"|"&C{r}&"|"&D{r},Маппинг!$E$2:$E${last_mp},0)),"")')
            legs.cell(r, 6, signed).number_format = MONEY
            legs.cell(r, 7, int(row.entry_id))
            r += 1
    last_leg = r - 1

    # P&L
    pl["A1"] = "Управленческий P&L, руб. — демо-пример ООО «СтальКонструкт-Демо»"
    pl["A1"].font = Font(bold=True, size=13)
    pl.cell(3, 1, "Статья").font = BOLD
    for j, month in enumerate(months, 2):
        cell = pl.cell(3, j, _month_date(month))
        cell.number_format = "yyyy-mm"
        cell.font = BOLD
    article_rows: list[int] = []
    for i, (line, kind) in enumerate(MANAGEMENT_LINES, 4):
        _text(pl.cell(i, 1), line)
        for j in range(2, len(months) + 2):
            col = get_column_letter(j)
            if kind == "article":
                formula = (f"=SUMIFS(Ноги!$F$2:$F${last_leg},Ноги!$E$2:$E${last_leg},$A{i},"
                           f"Ноги!$A$2:$A${last_leg},{col}$3)")
            else:
                formula = "=" + "+".join(f"{col}{a}" for a in article_rows)
            cell = pl.cell(i, j, formula)
            cell.number_format = MONEY
        if kind == "article":
            article_rows.append(i)
        else:
            for j in range(1, len(months) + 2):
                pl.cell(i, j).font = BOLD
                pl.cell(i, j).fill = SUBTOTAL_FILL
    pl.column_dimensions["A"].width = 28
    for j in range(2, len(months) + 2):
        pl.column_dimensions[get_column_letter(j)].width = 17
    pl.freeze_panes = "B4"

    for ws, widths in [(legs, [10, 8, 8, 24, 24, 18, 11]), (src, [7, 11, 13, 7, 7, 16, 24, 48]),
                       (mp, [8, 8, 24, 24, 30])]:
        for k, wdt in enumerate(widths, 1):
            ws.column_dimensions[get_column_letter(k)].width = wdt
        for cell in ws[1]:
            cell.font = BOLD
        ws.freeze_panes = "A2"

    if budget is not None:
        _budget_sheets(wb, budget)
    if volumes is not None:
        _tonnes_sheets(wb, volumes)
    # Листы с числами — сразу за «P&L», исходные данные — в конце.
    order = ["Как читать", "Изменения", "P&L", "План", "Тонны", "Ноги", "Проводки", "Маппинг", "Бюджет", "Отгрузка"]
    wb._sheets.sort(key=lambda ws: order.index(ws.title))

    path = Path(out_dir) / "report.xlsx"
    wb.save(path)
    return path
