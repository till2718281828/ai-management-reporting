"""Сайт выпуска: файлы выпуска, протоколы в HTML и экскурсия по пути одного числа.

`python -m pipeline.site --out site [--reissue output-v2] [--stress output-stress]` собирает папку для
GitHub Pages из готовых выпусков. Здесь ничего не считается: числа экскурсии берутся из реестра выпуска,
примеры проводок и правил разноски — из исходников, строки контролей и вердикт — из controls.md и
verification.md. Экскурсия ведёт по пути чистой прибыли за период с начала года: проводки → правило
разноски → статья P&L → контроли → строка реестра → карточка отчёта и ячейка Excel → слепая проверка →
перевыпуск → допуск человека.
"""
from __future__ import annotations

import argparse
import html
import re
import shutil
from pathlib import Path

import openpyxl
import pandas as pd

from pipeline.numbers import mln
from pipeline.reissue import WAS
from pipeline.render_html import CSS, MONTHS_RU, _labels

RELEASE_FILES = ["index.html", "report.xlsx", "registry.csv", "manifest.json", "controls.md", "verification.md"]
STRESS_FILES = ["stress-test.html", "stress-results.csv", "stress-results.json"]
DATA_FILES = ["journal.csv", "mapping.csv", "accounts.csv", "budget.csv", "volumes.csv", "commentary.csv"]
REPO = "https://github.com/till2718281828/ai-management-reporting/blob/main/"
NET = "Чистая прибыль"
PAGE = ('<!doctype html><html lang="ru"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1"><title>{title}</title>'
        '<style>{css}</style></head><body><main>\n{body}\n</main></body></html>\n')
TOUR_CSS = """
ol.tour { list-style:none; padding:0; counter-reset:step; }
li.step { counter-increment:step; border:1px solid var(--line); border-radius:10px; padding:14px 16px 10px;
          margin:0 0 12px; background:var(--panel); }
li.step h2 { margin:0 0 6px; font-size:16px; } li.step h2::before { content:counter(step) ". "; }
.who { display:inline-block; font-size:12px; padding:1px 8px; border-radius:10px; border:1px solid var(--line);
       color:var(--muted); margin-bottom:6px; }
li.step td, li.step th { white-space:normal; text-align:left; }
code { font-size:13px; }
"""


# ---------- протоколы: markdown → HTML ----------

def _inline(text: str) -> str:
    text = html.escape(text, quote=False)
    text = re.sub(r"`([^`]+)`", r"<code>\1</code>", text)
    return re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", text)


def md_to_html(markdown: str, title: str) -> str:
    """Простой markdown протоколов (заголовки, абзацы, списки с вложением, таблицы) → страница HTML."""
    out: list[str] = []
    lines = markdown.splitlines()
    depth = 0  # открытые <ul>
    i = 0

    def close_lists(to: int = 0) -> None:
        nonlocal depth
        while depth > to:
            out.append("</ul>")
            depth -= 1

    while i < len(lines):
        line = lines[i]
        item = re.match(r"^( *)- (.*)$", line)
        if item:
            level = len(item.group(1)) // 2 + 1
            while depth < level:
                out.append("<ul>")
                depth += 1
            close_lists(level)
            out.append(f"<li>{_inline(item.group(2))}</li>")
            i += 1
            continue
        close_lists()
        if line.startswith("|"):
            block = []
            while i < len(lines) and lines[i].startswith("|"):
                block.append(lines[i])
                i += 1
            cells = [[c.strip() for c in row.strip("|").split("|")] for row in block]
            head, body = cells[0], [r for r in cells[1:] if not all(re.fullmatch(r":?-+:?", c) for c in r)]
            out.append('<div class="table-wrap"><table><tr>' + "".join(f"<th>{_inline(c)}</th>" for c in head)
                       + "</tr>" + "".join("<tr>" + "".join(f"<td>{_inline(c)}</td>" for c in r) + "</tr>"
                                           for r in body) + "</table></div>")
            continue
        heading = re.match(r"^(#{1,3}) (.*)$", line)
        if heading:
            level = len(heading.group(1))
            out.append(f"<h{level}>{_inline(heading.group(2))}</h{level}>")
        elif line.strip():
            out.append(f"<p>{_inline(line)}</p>")
        i += 1
    close_lists()
    return PAGE.format(title=html.escape(title), css=CSS, body="\n".join(out))


# ---------- экскурсия ----------

def _registry(release: Path) -> pd.DataFrame:
    return pd.read_csv(release / "registry.csv", dtype={"period": str}, encoding="utf-8-sig")


def _row(registry: pd.DataFrame, indicator: str, measure: str, period: str) -> pd.Series:
    rows = registry[(registry["indicator"] == indicator) & (registry["measure"] == measure)
                    & (registry["period"] == period)]
    if rows.empty:
        raise KeyError(f"в реестре нет строки: {indicator} / {measure} / {period}")
    return rows.iloc[0]


def _rub(value: float) -> str:
    whole, _, frac = f"{abs(value):,.2f}".partition(".")
    return ("−" if value < 0 else "") + whole.replace(",", " ") + "," + frac


def _table(head: list[str], rows: list[list[str]]) -> str:
    return ('<div class="table-wrap"><table><tr>' + "".join(f"<th>{h}</th>" for h in head) + "</tr>"
            + "".join("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>" for r in rows) + "</table></div>")


def _excel_cells(release: Path, months: list[str]) -> tuple[str, str, str]:
    """Лист «P&L»: строка чистой прибыли и ячейки месяцев периода; формула последней ячейки."""
    sheet = openpyxl.load_workbook(release / "report.xlsx")["P&L"]
    header = next(r for r in sheet.iter_rows() if r[0].value == "Статья")
    columns = [c.column_letter for c in header[1:] if c.value is not None
               and c.value.strftime("%Y-%m") in months]
    row = next(r[0].row for r in sheet.iter_rows() if r[0].value == NET)
    first, last = f"{columns[0]}{row}", f"{columns[-1]}{row}"
    return f"{first}:{last}", last, str(sheet[last].value)


def render_tour(release: Path, data: Path, reissue: Path | None = None) -> str:
    """Страница экскурсии для выпуска release (исходники — data, перевыпуск — reissue). Ссылки — от tour/."""
    release, data = Path(release), Path(data)
    registry = _registry(release)
    month, _, ytd, _ = _labels(registry)
    year = month[:4]
    month_name = f"{MONTHS_RU[int(month[5:]) - 1]} {year}"
    months = [f"{year}-{m:02d}" for m in range(1, int(month[5:]) + 1)]
    net = _row(registry, NET, "значение", ytd)
    before_tax = _row(registry, "Прибыль до налога", "значение", ytd)
    tax = _row(registry, "Налог на прибыль", "значение", ytd)
    has_plan = ((registry["indicator"] == NET) & (registry["measure"] == "план")
                & (registry["period"] == ytd)).any()

    journal = pd.read_csv(data / "journal.csv", dtype=str, encoding="utf-8-sig")
    in_period = journal[journal["date"].str[:7].isin(months)]
    closing = in_period[(in_period["date"].str[:7] == month)
                        & ((in_period["debit"] == "99") | (in_period["credit"] == "99"))]
    mapping = pd.read_csv(data / "mapping.csv", dtype=str, encoding="utf-8-sig").fillna("")
    tax_rules = mapping[(mapping["account"] == "99") & (mapping["article"] == "Налог на прибыль")]
    controls = [line[2:].strip() for line in (release / "controls.md").read_text(encoding="utf-8").splitlines()
                if line.startswith("- ") and ("УУ = БУ" in line or "главной книгой" in line)]
    verdict = re.search(r"\*\*Вердикт: ([^*]+)\*\*", (release / "verification.md").read_text(encoding="utf-8"))
    cells, last_cell, formula = _excel_cells(release, months)

    steps = []

    def step(title: str, who: str, body: str, links: list[tuple[str, str]]) -> None:
        refs = " · ".join(f'<a href="{href}">{html.escape(text)}</a>' for text, href in links)
        steps.append(f'<li class="step"><h2>{title}</h2><span class="who">{who}</span>\n{body}\n'
                     f"<p>Файл: {refs}</p></li>")

    step("Проводки", "Человек",
         f"<p>Бухгалтерия ведёт учёт: проводок в главной книге за {ytd} — {len(in_period)}. Финансовый результат "
         f"месяца собирается на счёте 99 — так выглядят проводки по нему за {month_name}:</p>"
         + _table(["Дата", "Дебет", "Кредит", "Сумма, ₽", "Содержание"],
                  [[r.date, r.debit, r.credit, _rub(float(r.amount)), html.escape(r.description)]
                   for r in closing.itertuples()]),
         [("journal.csv", "../data/journal.csv")])
    step("Правило разноски", "Человек",
         "<p>Владелец методики записал, какая сторона какого счёта попадает в какую статью P&amp;L. Налог на "
         "прибыль — это проводки по счёту 99 с аналитикой «Налог на прибыль»:</p>"
         + _table(["Счёт", "Сторона", "Аналитика", "Статья"],
                  [[r.account, r.side, html.escape(r.cost_item), html.escape(r.article)]
                   for r in tax_rules.itertuples()]),
         [("mapping.csv", "../data/mapping.csv"), ("методика", REPO + "docs/methodology.md")])
    step("Статья P&amp;L", "Программа",
         f"<p>Программа разносит проводки по правилам и складывает статьи. Прибыль до налога "
         f"{mln(before_tax['value'])} млн ₽, налог на прибыль {mln(abs(tax['value']))} млн ₽, "
         f"чистая прибыль {mln(net['value'])} млн ₽ за {ytd}. ИИ в расчёте не участвует.</p>",
         [("реестр чисел", "../registry.csv")])
    step("Контроли", "Программа",
         "<p>До выпуска программа сверяет управленческий учёт с бухгалтерским и с главной книгой. "
         "Любое расхождение останавливает выпуск:</p><ul>"
         + "".join(f"<li>{html.escape(c)}</li>" for c in controls) + "</ul>",
         [("контроли выпуска", "../controls.html")])
    step("Строка реестра", "Программа",
         f"<p>Число записано в реестр: строка <code>{net['id']}</code> — {NET}, {net['measure']}, {ytd}, "
         f"{_rub(net['value'])} ₽, источник: {html.escape(net['source'])}. В отчёт число попадает только "
         f"отсюда.</p>",
         [("registry.csv", "../registry.csv")])
    step("Карточка отчёта и ячейка Excel", "Программа",
         f"<p>В отчёте карточка «{NET}» показывает {mln(net['value'])} млн ₽"
         + (" рядом с планом" if has_plan else "")
         + ". Наведите курсор на число: подсказка назовёт строку реестра и формулу блока. "
         f"В Excel-книге на листе «P&amp;L» чистая прибыль по месяцам {ytd} — ячейки {cells}, их сумма — "
         f"{mln(net['value'])} млн ₽. В ячейках формулы, "
         f"а не вписанные числа, например <code>{html.escape(formula)}</code> в {last_cell}.</p>",
         [("отчёт", "../index.html"), ("report.xlsx", "../report.xlsx")])
    step("Слепая проверка", "Программа и ИИ-агент",
         f"<p>Скрипт и ИИ-агент пересчитывают выпуск заново из проводок, не видя кода расчёта. Вердикт этого "
         f"выпуска: «{html.escape(verdict.group(1)) if verdict else 'нет протокола'}». Если перед отправкой "
         f"поправить карточку руками, протокол напишет: «{NET} (значение, {ytd}) — в отчёте "
         f"{mln(net['value'] + 10_000_000)}, по пересчёту {mln(net['value'])}» и запретит отправку.</p>",
         [("протокол проверки", "../verification.html"),
          ("протокол агента", REPO + "docs/agent-run-v3.md")])
    if reissue is not None:
        reg2 = _registry(Path(reissue))
        was = reg2[(reg2["indicator"] == NET) & (reg2["measure"] == WAS)
                   & (reg2["period"].str.len() == 7)]
        rows = []
        for r in was.itertuples():
            now = _row(reg2, NET, "значение", r.period)["value"]
            if mln(now) != mln(r.value):
                rows.append([r.period, mln(r.value), mln(now)])
        body = ("<p>После отправки в учёт пришли поздние проводки. Новый выпуск сверяется с отправленным "
                "и первым блоком показывает, что изменилось и почему. Причину даёт владелец статьи; число, "
                "изменившееся без причины, останавливает перевыпуск. Чистая прибыль, млн ₽:</p>"
                + _table(["Месяц", "Было", "Стало"], rows))
        links = [("перевыпуск", "../reissue/index.html"), ("протокол перевыпуска", "../reissue/verification.html")]
    else:
        body = "<p>Перевыпуска у этого выпуска нет.</p>"
        links = [("методика перевыпуска", REPO + "docs/methodology.md")]
    step("Перевыпуск «было / стало»", "Программа и владелец статьи", body, links)
    step("Допуск к отправке", "Человек",
         "<p>Экономист проходит чек-лист приёмки: каждое ключевое число на своём месте, причины отклонений "
         "от владельцев статей, протоколы чистые. Наверх отчёт уходит только после его явного «ок».</p>",
         [("чек-лист", REPO + ".claude/skills/management-report/checklist.md"),
          ("документ для экономистов", REPO + "docs/for-finance-team.md")])

    body = (f"<h1>Путь одного числа: чистая прибыль за {ytd}</h1>\n"
            f'<p class="sub">Экскурсия по настоящему выпуску демо: от проводок до «ок». У каждого шага — кто его '
            f'делает и файл выпуска, где это видно. <a href="../index.html">Отчёт</a></p>\n'
            f'<ol class="tour">{"".join(steps)}</ol>')
    return PAGE.format(title=f"Путь одного числа — {ytd}", css=CSS + TOUR_CSS, body=body)


# ---------- сборка сайта ----------

def _copy_release(release: Path, dest: Path, title: str) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    for name in RELEASE_FILES:
        shutil.copy2(release / name, dest / name)
    for name, what in (("controls", "Контроли выпуска"), ("verification", "Протокол слепой проверки")):
        page = md_to_html((release / f"{name}.md").read_text(encoding="utf-8"), f"{what} — {title}")
        (dest / f"{name}.html").write_text(page, encoding="utf-8", newline="\n")


def build_site(release: Path, data: Path, dest: Path, reissue: Path | None = None,
               stress: Path | None = None) -> Path:
    dest = Path(dest)
    _copy_release(Path(release), dest, "выпуск 1")
    if reissue is not None:
        _copy_release(Path(reissue), dest / "reissue", "перевыпуск")
    if stress is not None:
        for name in STRESS_FILES:
            shutil.copy2(Path(stress) / name, dest / name)
    (dest / "data").mkdir(exist_ok=True)
    for name in DATA_FILES:
        if (Path(data) / name).exists():
            shutil.copy2(Path(data) / name, dest / "data" / name)
    (dest / "tour").mkdir(exist_ok=True)
    (dest / "tour" / "index.html").write_text(render_tour(release, data, reissue), encoding="utf-8",
                                              newline="\n")
    return dest


def main() -> None:
    parser = argparse.ArgumentParser(description="Сборка сайта выпуска для GitHub Pages")
    parser.add_argument("--release", default="output")
    parser.add_argument("--data", default="data")
    parser.add_argument("--reissue", default=None)
    parser.add_argument("--stress", default=None)
    parser.add_argument("--out", default="site")
    args = parser.parse_args()
    dest = build_site(Path(args.release), Path(args.data), Path(args.out),
                      Path(args.reissue) if args.reissue else None, Path(args.stress) if args.stress else None)
    print(f"Сайт собран: {dest}")


if __name__ == "__main__":
    main()
