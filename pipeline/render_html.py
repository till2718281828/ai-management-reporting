"""Одностраничный отчёт руководителю: output/index.html.

Все числа берутся из реестра (registry.csv) — здесь ничего не считается, только выбирается и
форматируется. Причины отклонений — из data/commentary.csv (их пишет экономист; в тексте причин
чисел нет): колонка base — к чему причина, «план» или «прошлый год». Нет причины — так и написано.

С бюджетом (budget.csv) первым после карточек идёт блок «Отклонения от плана», вторым — отклонения
к прошлому году; в таблице P&L — колонки плана. С тоннами (volumes.csv) — блок «Тонны и рубли на тонну».

Каждый блок страницы обёрнут в <section data-block="…">: идентификатор — имя паспорта блока
в passports/ (назначение, источник, формула, владелец, контроли, строки реестра).

При перевыпуске первым идёт блок «Что изменилось с прошлой отправки» (reissue_changes): было, стало,
изменение и причина — причины статей из reissue_reasons.csv (их даёт владелец статьи), у итогов —
статьи, из-за которых они изменились. График помечает свои строки реестра атрибутом data-rows.

Подсказка у числа: скрипт в конце страницы ставит каждому <span data-r> атрибут title — строка реестра
(id, показатель, мера, период, источник) и формула блока из его паспорта. Разметка самого числа не меняется.
"""
from __future__ import annotations

import html
import json
import re
from pathlib import Path

import pandas as pd
import yaml

from pipeline.build_pl import MANAGEMENT_LINES
from pipeline.numbers import format_number
from pipeline.reissue import DELTA, WAS, shown_changes

COMPANY = "ООО «СтальКонструкт-Демо»"
MONTHS_RU = ["январь", "февраль", "март", "апрель", "май", "июнь", "июль", "август",
             "сентябрь", "октябрь", "ноябрь", "декабрь"]
MONTHS_DATIVE = ["январю", "февралю", "марту", "апрелю", "маю", "июню", "июлю", "августу",
                 "сентябрю", "октябрю", "ноябрю", "декабрю"]
MONTH_LETTERS = "ЯФМАМИИАСОНД"
DEVIATIONS_MAX = 5
DEVIATION_FLOOR_RUB = 5_000_000  # меньшее отклонение руководителю не показываем
PLAN_DEVIATION_LINES = [name for name, kind in MANAGEMENT_LINES if kind == "article" and name != "Налог на прибыль"]
SIGNED_LINES = ("Выручка", "Прочие доходы и расходы")  # у остальных статей расходы показаны модулем
NO_CAUSE = "Причина не установлена — нужен разбор с владельцем статьи."
TONNES = "Отгрузка, т"
PASSPORTS = Path(__file__).resolve().parents[1] / "passports"
PER_TONNE = ("Выручка на тонну", "Себестоимость на тонну")

CSS = """
:root { --ink:#1d2433; --muted:#5b6475; --line:#e3e6ec; --bg:#ffffff; --panel:#f6f7f9;
        --bad:#b42318; --good:#067647; --accent:#2a5bd7; }
@media (prefers-color-scheme: dark) {
  :root { --ink:#e8ebf1; --muted:#a3abba; --line:#2c3342; --bg:#141821; --panel:#1c212c;
          --bad:#f97066; --good:#47cd89; --accent:#7aa2ff; } }
* { box-sizing: border-box; }
body { margin:0; background:var(--bg); color:var(--ink);
       font:15px/1.5 -apple-system, "Segoe UI", Roboto, Arial, sans-serif; }
main { max-width:980px; margin:0 auto; padding:28px 16px 48px; }
h1 { font-size:24px; margin:0 0 4px; } h2 { font-size:17px; margin:32px 0 12px; }
.sub { color:var(--muted); margin:0 0 20px; }
.tiles { display:grid; grid-template-columns:repeat(auto-fit, minmax(min(260px, 100%), 1fr)); gap:12px; }
.tile { background:var(--panel); border:1px solid var(--line); border-radius:10px; padding:14px 16px; }
.tile .k { color:var(--muted); font-size:13px; } .tile .v { font-size:24px; font-weight:600; margin:4px 0; white-space:nowrap; }
.tile .d { font-size:13px; color:var(--muted); }
span[data-r] { border-bottom:1px dotted var(--muted); cursor:help; }
.bad { color:var(--bad); } .good { color:var(--good); }
ol.dev { padding-left:20px; } ol.dev li { margin:0 0 12px; } ol.dev .why { color:var(--muted); }
.table-wrap { overflow-x:auto; }
table { border-collapse:collapse; width:100%; font-variant-numeric:tabular-nums; }
th, td { padding:6px 10px; border-bottom:1px solid var(--line); text-align:right; white-space:nowrap; }
th:first-child, td:first-child { text-align:left; }
th { color:var(--muted); font-weight:500; font-size:13px; border-bottom:2px solid var(--ink); }
tr.art td:first-child { padding-left:26px; color:var(--ink); }
tr.sub td { font-weight:700; color:var(--ink); background:var(--panel);
            border-top:2px solid var(--line); border-bottom:2px solid var(--line); }
tr.total td { font-weight:700; background:var(--panel); border-top:2px solid var(--ink);
              border-bottom:3px double var(--ink); font-size:16px; }
svg text { fill:var(--muted); font-size:11px; }
.legend { color:var(--muted); font-size:13px; }
.legend i { display:inline-block; width:10px; height:10px; border-radius:2px; margin:0 4px 0 12px; }
.note { color:var(--muted); font-size:13px; margin:0 0 10px; }
table.changes th:last-child { text-align:left; }
table.changes td.why { white-space:normal; text-align:left; color:var(--muted); min-width:240px; }
table.changes tr.group td { text-align:left; font-weight:600; color:var(--ink); background:var(--panel); }
footer { margin-top:36px; color:var(--muted); font-size:13px; border-top:1px solid var(--line); padding-top:12px; }
"""


def _month_dative(month: str) -> str:
    return f"{MONTHS_DATIVE[int(month[5:]) - 1]} {month[:4]}"


def _month_name(month: str) -> str:
    return f"{MONTHS_RU[int(month[5:]) - 1]} {month[:4]}"


def _cls(value: float, good_if_positive: bool = True) -> str:
    if value == 0:
        return ""
    return "good" if (value > 0) == good_if_positive else "bad"


class Numbers:
    """Числа отчёта из реестра. Каждое выводится с привязкой к строке: id и формат (см. pipeline.numbers)."""

    def __init__(self, registry: pd.DataFrame) -> None:
        self.rows = {(i, m, p): (rid, v) for rid, i, m, p, v in
                     zip(registry["id"], registry["indicator"], registry["measure"], registry["period"],
                         registry["value"])}

    def value(self, indicator: str, measure: str, period: str) -> float:
        return self._row(indicator, measure, period)[1]

    def has(self, indicator: str, measure: str, period: str) -> bool:
        return (indicator, measure, period) in self.rows

    def show(self, indicator: str, measure: str, period: str, fmt: str) -> str:
        rid, value = self._row(indicator, measure, period)
        return f'<span data-r="{rid}" data-f="{fmt}">{format_number(value, fmt)}</span>'

    def _row(self, indicator: str, measure: str, period: str) -> tuple[str, float]:
        key = (indicator, measure, period)
        if key not in self.rows:
            raise KeyError(f"в реестре нет числа: {indicator} / {measure} / {period}")
        return self.rows[key]


def _labels(registry: pd.DataFrame) -> tuple[str, str, str, str]:
    months = sorted(p for p in registry["period"].unique() if len(p) == 7 and p[4] == "-")
    month = months[-1]
    month_ly = f"{int(month[:4]) - 1}{month[4:]}"
    year, mm = int(month[:4]), int(month[5:])
    ytd, ytd_ly = f"{mm}М{year}", f"{mm}М{year - 1}"
    return month, month_ly, ytd, ytd_ly


def _tiles(n: Numbers, month: str, month_ly: str, ytd: str, ytd_ly: str) -> str:
    tiles = []

    def tile(title: str, value: str, detail: str) -> None:
        tiles.append(f'<div class="tile"><div class="k">{title}</div><div class="v">{value}</div>'
                     f'<div class="d">{detail}</div></div>')

    for line in ("Выручка", "EBITDA", "Чистая прибыль"):
        period = f"{ytd} к {ytd_ly}"
        cls = _cls(n.value(line, "изменение %", period))
        detail = f'<span class="{cls}">{n.show(line, "изменение %", period, "pct|+")} %</span> к {ytd_ly}'
        if n.has(line, "отклонение от плана %", ytd):
            plan_cls = _cls(n.value(line, "отклонение от плана %", ytd))
            detail = (f'план {n.show(line, "план", ytd, "mln")} млн ₽ · <span class="{plan_cls}">'
                      f'{n.show(line, "отклонение от плана %", ytd, "pct|+")} %</span> к плану<br>' + detail)
        if line != "Выручка":
            detail += f' · рентабельность {n.show(line, "рентабельность %", ytd, "pct")} %'
        tile(f"{line}, {ytd}", f'{n.show(line, "значение", ytd, "mln")} млн ₽', detail)
    for line in ("Выручка", "Чистая прибыль"):
        period = f"{month} к {month_ly}"
        cls = _cls(n.value(line, "изменение %", period))
        tile(f"{line}, {_month_name(month)}", f'{n.show(line, "значение", month, "mln")} млн ₽',
             f'<span class="{cls}">{n.show(line, "изменение %", period, "pct|+")} %</span> '
             f"к {_month_dative(month_ly)}")
    tile(f"Рентабельность по чистой прибыли, {ytd}",
         f'{n.show("Чистая прибыль", "рентабельность %", ytd, "pct")} %',
         f'{n.show("Чистая прибыль", "рентабельность %", ytd_ly, "pct")} % за {ytd_ly}')
    return '<div class="tiles">' + "".join(tiles) + "</div>"


def _deviations(n: Numbers, registry: pd.DataFrame, commentary: pd.DataFrame, ytd: str, ytd_ly: str) -> str:
    """Статьи, ушедшие от пропорции к выручке сильнее порога. Затраты показаны модулем, рост — плюсом."""
    period = f"{ytd} к {ytd_ly}"
    measure = "отклонение сверх роста выручки"
    dev = registry[(registry["measure"] == measure) & (registry["period"] == period)]
    dev = dev[dev["value"].abs() >= DEVIATION_FLOOR_RUB]
    dev = dev.reindex(dev["value"].abs().sort_values(ascending=False).index).head(DEVIATIONS_MAX)
    ly = commentary[commentary["base"] == "прошлый год"] if "base" in commentary else commentary
    causes = dict(zip(ly["article"], ly["cause"]))
    revenue_word = "росте" if n.value("Выручка", "изменение %", period) > 0 else "снижении"
    items = []
    for article, value in zip(dev["indicator"], dev["value"]):
        verdict = "хуже" if value < 0 else "лучше"
        cause = causes.get(article)
        why = html.escape(cause) if cause else "Причина не установлена — нужен разбор с владельцем статьи."
        # Статьи затрат отрицательны; изменение % — к модулю базы, минус = расходы выросли → показываем «neg».
        items.append(
            f'<li><b>{html.escape(article)}</b>: <span class="{_cls(value)}">на '
            f'{n.show(article, measure, period, "mln|abs")} млн ₽ {verdict} пропорции к выручке</span>. '
            f'Расходы {ytd}: {n.show(article, "значение", ytd, "mln|abs")} млн ₽ против '
            f'{n.show(article, "значение", ytd_ly, "mln|abs")} млн ₽ за {ytd_ly} '
            f'({n.show(article, "изменение %", period, "pct|neg|+")} %) при {revenue_word} выручки на '
            f'{n.show("Выручка", "изменение %", period, "pct|abs")} %.'
            f'<br><span class="why">{why}</span></li>')
    if not items:
        return "<p>Существенных отклонений нет.</p>"
    return '<ol class="dev">' + "".join(items) + "</ol>"


def _plan_deviations(n: Numbers, registry: pd.DataFrame, commentary: pd.DataFrame, ytd: str) -> str:
    """Статьи, ушедшие от бюджета сильнее порога. Плюс — лучше плана для прибыли, минус — хуже."""
    measure = "отклонение от плана"
    dev = registry[(registry["measure"] == measure) & (registry["period"] == ytd)
                   & registry["indicator"].isin(PLAN_DEVIATION_LINES)]
    dev = dev[dev["value"].abs() >= DEVIATION_FLOOR_RUB]
    dev = dev.reindex(dev["value"].abs().sort_values(ascending=False).index).head(DEVIATIONS_MAX)
    to_plan = commentary[commentary["base"] == "план"] if "base" in commentary else commentary.iloc[0:0]
    causes = dict(zip(to_plan["article"], to_plan["cause"]))
    items = []
    for article, value in zip(dev["indicator"], dev["value"]):
        verdict = "хуже" if value < 0 else "лучше"
        fmt = "mln" if article in SIGNED_LINES else "mln|abs"
        cause = causes.get(article)
        why = html.escape(cause) if cause else NO_CAUSE
        pct = (f' ({n.show(article, "отклонение от плана %", ytd, "pct|+")} %)'
               if n.has(article, "отклонение от плана %", ytd) else "")
        items.append(
            f'<li><b>{html.escape(article)}</b>: <span class="{_cls(value)}">на '
            f'{n.show(article, measure, ytd, "mln|abs")} млн ₽ {verdict} плана</span>. '
            f'Факт {ytd}: {n.show(article, "значение", ytd, fmt)} млн ₽, план: '
            f'{n.show(article, "план", ytd, fmt)} млн ₽{pct}.'
            f'<br><span class="why">{why}</span></li>')
    if not items:
        return "<p>Существенных отклонений от плана нет.</p>"
    return ('<p class="note">Плюс — лучше плана для прибыли, минус — хуже; расходы показаны модулем.</p>'
            '<ol class="dev">' + "".join(items) + "</ol>")


def _tonnes(n: Numbers, registry: pd.DataFrame, ytd: str, ytd_ly: str) -> str:
    """Тонны по заводу и видам продукции, выручка и себестоимость на тонну: факт, план, прошлый год."""
    products = [i for i in dict.fromkeys(registry["indicator"]) if i.startswith(f"{TONNES} · ")]
    has_plan = n.has(TONNES, "план", ytd)
    head = (f"<tr><th>Показатель</th><th>{ytd_ly}</th>" + (f"<th>План {ytd}</th>" if has_plan else "")
            + f"<th>{ytd}</th>" + ("<th>Δ к плану %</th>" if has_plan else "") + f"<th>Δ к {ytd_ly} %</th></tr>")

    def pct(line: str, measure: str, period: str) -> str:
        return n.show(line, measure, period, "pct|+") if n.has(line, measure, period) else "—"

    rows = []
    for line in [TONNES] + products + list(PER_TONNE):
        fmt = "t" if line.startswith(TONNES) else "kpt"
        if line == TONNES:
            name, cls = "Отгрузка, т", ' class="sub"'
        elif line.startswith(TONNES):
            name, cls = line.split(" · ", 1)[1], ' class="art"'
        else:
            name, cls = f"{line}, тыс. ₽", ' class="sub"'
        cells = [n.show(line, "значение", ytd_ly, fmt)]
        if has_plan:
            cells.append(n.show(line, "план", ytd, fmt) if n.has(line, "план", ytd) else "—")
        cells.append(n.show(line, "значение", ytd, fmt))
        if has_plan:
            cells.append(pct(line, "отклонение от плана %", ytd))
        cells.append(pct(line, "изменение %", f"{ytd} к {ytd_ly}"))
        rows.append(f"<tr{cls}><td>{html.escape(name)}</td>" + "".join(f"<td>{c}</td>" for c in cells) + "</tr>")
    note = ('<p class="note">Тонны — данные отдела сбыта. Выручка и себестоимость на тонну — по заводу в целом; '
            "себестоимость — производственные статьи P&amp;L: материалы, персонал производства, энергия, ремонты, "
            "прочие производственные. У себестоимости на тонну плюс в Δ % — тонна обошлась дороже.</p>")
    return note + f'<div class="table-wrap"><table>{head}{"".join(rows)}</table></div>'


def _table(n: Numbers, month: str, month_ly: str, ytd: str, ytd_ly: str) -> str:
    has_plan = n.has("Выручка", "план", ytd)
    plan_head = f"<th>План {ytd}</th>" if has_plan else ""
    plan_dev_head = "<th>Δ к плану</th><th>Δ к плану %</th>" if has_plan else ""
    head = (f"<tr><th>Статья, млн ₽</th><th>{ytd_ly}</th>{plan_head}<th>{ytd}</th>{plan_dev_head}"
            f"<th>Δ к {ytd_ly}</th><th>Δ %</th><th>{month_ly}</th><th>{month}</th><th>Δ %</th></tr>")
    rows = []
    for line, kind in MANAGEMENT_LINES:
        def change_pct(cur: str, base: str) -> str:
            period = f"{cur} к {base}"
            return n.show(line, "изменение %", period, "pct|+") if n.has(line, "изменение %", period) else "—"
        plan = [n.show(line, "план", ytd, "mln")] if has_plan else []
        plan_dev = ([n.show(line, "отклонение от плана", ytd, "mln|+"),
                     n.show(line, "отклонение от плана %", ytd, "pct|+")
                     if n.has(line, "отклонение от плана %", ytd) else "—"] if has_plan else [])
        cells = [n.show(line, "значение", ytd_ly, "mln"), *plan, n.show(line, "значение", ytd, "mln"), *plan_dev,
                 n.show(line, "изменение", f"{ytd} к {ytd_ly}", "mln|+"), change_pct(ytd, ytd_ly),
                 n.show(line, "значение", month_ly, "mln"), n.show(line, "значение", month, "mln"),
                 change_pct(month, month_ly)]
        # Статьи — с отступом, промежуточные итоги и выручка — жирным на подложке, чистая прибыль — двойной чертой.
        if line == MANAGEMENT_LINES[-1][0]:
            cls = ' class="total"'
        elif kind == "subtotal" or line == "Выручка":
            cls = ' class="sub"'
        else:
            cls = ' class="art"'
        rows.append(f"<tr{cls}><td>{html.escape(line)}</td>" + "".join(f"<td>{c}</td>" for c in cells) + "</tr>")
    return f'<div class="table-wrap"><table>{head}{"".join(rows)}</table></div>'


def _chart(reg: pd.DataFrame) -> str:
    """Выручка (столбики) и чистая прибыль (линия) по месяцам. Подписей-чисел нет — только форма.

    Строки реестра, по которым построен график, перечислены в атрибуте data-rows.
    """
    monthly = reg[(reg["measure"] == "значение") & reg["period"].str.fullmatch(r"\d{4}-\d{2}")]
    used = monthly[monthly["indicator"].isin(["Выручка", "Чистая прибыль"])]
    months = sorted(monthly["period"].unique())
    rev = monthly[monthly["indicator"] == "Выручка"].set_index("period")["value"]
    net = monthly[monthly["indicator"] == "Чистая прибыль"].set_index("period")["value"]
    w, h, pad = 940, 200, 24
    top = max(rev.max(), 1)
    step = (w - 2 * pad) / len(months)
    bars, points, labels = [], [], []
    for i, m in enumerate(months):
        x = pad + i * step
        bh = (h - 2 * pad) * rev[m] / top
        bars.append(f'<rect x="{x + step * 0.15:.1f}" y="{h - pad - bh:.1f}" width="{step * 0.7:.1f}" '
                    f'height="{bh:.1f}" rx="2" fill="var(--accent)" opacity="0.35"/>')
        ny = h - pad - (h - 2 * pad) * net[m] / top * 4  # прибыль в масштабе ×4 для читаемости
        points.append(f"{x + step / 2:.1f},{ny:.1f}")
        labels.append(f'<text x="{x + step / 2:.1f}" y="{h - 6}" text-anchor="middle">'
                      f"{MONTH_LETTERS[int(m[5:]) - 1]}</text>")
    line = f'<polyline points="{" ".join(points)}" fill="none" stroke="var(--good)" stroke-width="2"/>'
    years = sorted({m[:4] for m in months})
    legend = (f'<div class="legend">{" — ".join(years)}: <i style="background:var(--accent);opacity:.35"></i>'
              f'выручка <i style="background:var(--good)"></i>чистая прибыль (в увеличенном масштабе)</div>')
    return (f'<svg viewBox="0 0 {w} {h}" width="100%" role="img" aria-label="Выручка и чистая прибыль по месяцам" '
            f'data-rows="{" ".join(used["id"])}">'
            + "".join(bars) + line + "".join(labels) + "</svg>" + legend)


def _period_name(period: str) -> str:
    return _month_name(period) if len(period) == 7 and period[4] == "-" else period


def _reissue(n: Numbers, changes: pd.DataFrame, manifest: dict) -> str:
    """Блок перевыпуска: каждое изменившееся значение — было, стало, изменение и причина."""
    sha = manifest["previous_registry"]["sha256"][:16]
    shown = shown_changes(changes)
    intro = ("<p class=\"note\">Отчёт перевыпущен: после отправки в учёт попали правки. Было — из отправленного "
             f"выпуска (реестр чисел, SHA-256 {sha}…), стало — из этого выпуска. Причину по статье дал её "
             "владелец; итоги и нарастающий итог пересчитаны из тех же статей. Остальные изменившиеся числа "
             "отчёта (Δ, проценты, рентабельность) — следствие этих же правок; других изменений нет — "
             "это проверяет контроль выпуска.</p>")
    if shown.empty:
        return "<p>Числа совпадают с отправленным выпуском.</p>"
    head = ("<tr><th>Показатель</th><th>Период</th><th>Было, млн ₽</th><th>Стало, млн ₽</th>"
            "<th>Изменение, млн ₽</th><th>Причина</th></tr>")
    rows, group = [], None
    for r in shown.itertuples(index=False):
        if r.primary != group:
            group = r.primary
            title = ("Статьи: что изменилось и почему" if r.primary
                     else "Итоги и нарастающий итог — пересчитаны из статей выше")
            rows.append(f'<tr class="group"><td colspan="6">{title}</td></tr>')
        if r.primary:
            why = f"{html.escape(r.cause)}<br>Причину дал: {html.escape(r.owner)}."
        else:
            names = re.sub(r"\((\d{4}-\d{2})\)", lambda m: f"({_month_name(m.group(1))})", r.basis)
            why = f"Из-за изменения: {html.escape(names)}."
        cells = [html.escape(r.indicator), _period_name(r.period),
                 n.show(r.indicator, WAS, r.period, "mln"), n.show(r.indicator, "значение", r.period, "mln"),
                 n.show(r.indicator, DELTA, r.period, "mln|+")]
        rows.append("<tr>" + "".join(f"<td>{c}</td>" for c in cells) + f'<td class="why">{why}</td></tr>')
    return intro + f'<div class="table-wrap"><table class="changes">{head}{"".join(rows)}</table></div>'


def _hints(registry: pd.DataFrame, body: str) -> str:
    """Скрипт подсказок: карта «id → строка реестра» для чисел страницы и формулы блоков из паспортов."""
    shown = set(re.findall(r'data-r="([^"]*)"', body))
    rows = registry[registry["id"].isin(shown)]
    hints = {r.id: f"Строка реестра {r.id}: {r.indicator} · {r.measure} · {r.period}. Источник: {r.source}."
             for r in rows.itertuples()}
    blocks = set(re.findall(r'<section data-block="([^"]*)"', body))
    formulas = {}
    for path in sorted(PASSPORTS.glob("*.yaml")):
        passport = yaml.safe_load(path.read_text(encoding="utf-8"))
        if passport.get("where") == "html" and passport.get("marker") in blocks:
            formulas[passport["marker"]] = " ".join(str(passport.get("formula", "")).split())

    def as_js(value: dict) -> str:
        return json.dumps(value, ensure_ascii=False).replace("</", "<\\/")

    return (f"<script>\nconst HINTS = {as_js(hints)};\nconst FORMULAS = {as_js(formulas)};\n"
            "document.querySelectorAll('span[data-r]').forEach(function (s) {\n"
            "  var hint = HINTS[s.dataset.r]; if (!hint) return;\n"
            "  var block = s.closest('section[data-block]');\n"
            "  var formula = block && FORMULAS[block.dataset.block];\n"
            "  s.title = hint + (formula ? '\\nФормула блока: ' + formula : '');\n"
            "  s.tabIndex = 0;\n});\n</script>")


def render_html(out_dir: Path, registry: pd.DataFrame, commentary: pd.DataFrame, manifest: dict,
                changes: pd.DataFrame | None = None) -> Path:
    """changes — таблица изменений перевыпуска (pipeline.reissue.reconcile); None — обычный выпуск."""
    month, month_ly, ytd, ytd_ly = _labels(registry)
    n = Numbers(registry)
    sha = manifest["sources"]["journal.csv"]["sha256"][:16]
    plan = "" if not n.has("Выручка", "план", ytd) else f"""<section data-block="plan_deviations">
<h2>Отклонения от плана, {ytd}</h2>
{_plan_deviations(n, registry, commentary, ytd)}
</section>
"""
    tonnes = "" if not n.has(TONNES, "значение", ytd) else f"""<section data-block="tonnes">
<h2>Тонны и рубли на тонну, {ytd}</h2>
{_tonnes(n, registry, ytd, ytd_ly)}
</section>
"""
    budget_note = ("" if not plan else
                   "План — утверждённый бюджет года (budget.csv), без корректировок в течение года; "
                   "отклонение от плана — факт минус план, плюс — лучше плана для прибыли.\n")
    reissue = "" if changes is None else f"""<section data-block="reissue_changes">
<h2>Что изменилось с прошлой отправки</h2>
{_reissue(n, changes, manifest)}
</section>
"""
    body = f"""<main>
<h1>Управленческий P&amp;L · {ytd}</h1>
<p class="sub">{COMPANY} — демо-пример на синтетических данных · отчётный месяц: {_month_name(month)}</p>
{reissue}<section data-block="kpi_tiles">
{_tiles(n, month, month_ly, ytd, ytd_ly)}
</section>
{plan}<section data-block="deviations">
<h2>Отклонения сверх роста выручки, {ytd} к {ytd_ly}</h2>
{_deviations(n, registry, commentary, ytd, ytd_ly)}
</section>
{tonnes}<section data-block="monthly_chart">
<h2>Помесячная динамика</h2>
{_chart(registry)}
</section>
<section data-block="pl_table">
<h2>P&amp;L</h2>
{_table(n, month, month_ly, ytd, ytd_ly)}
</section>
<footer>
Источник: проводки по счетам РСБУ (journal.csv), разнесены по статьям правилами mapping.csv;
SHA-256 journal.csv: {sha}…; проводки по {manifest['journal_last_date']} включительно.
Все числа отчёта взяты из реестра чисел выпуска и сверены с ним; контроли выпуска пройдены.
Наведите курсор на число: подсказка покажет его строку реестра, источник и формулу блока.
{budget_note}Оговорки: затраты закрываются на счёт продаж ежемесячно без незавершённого производства;
амортизация показана отдельной строкой, а не внутри себестоимости и управленческих расходов;
«отклонение сверх роста выручки» — факт статьи минус база прошлого года, пересчитанная на рост выручки;
Δ % считается к модулю базы, поэтому минус всегда означает изменение в худшую для прибыли сторону.
</footer>
</main>"""
    page = (f'<!doctype html><html lang="ru"><head><meta charset="utf-8">'
            f'<meta name="viewport" content="width=device-width, initial-scale=1">'
            f"<title>P&amp;L {ytd} — демо</title><style>{CSS}</style></head><body>{body}\n"
            f"{_hints(registry, body)}</body></html>\n")
    path = Path(out_dir) / "index.html"
    path.write_text(page, encoding="utf-8", newline="\n")
    return path
