"""v3: план, тонны и рубли на тонну — реестр, контроли, перевыпуск. Ожидания посчитаны вручную, не конвейером."""
import shutil
from decimal import Decimal
from pathlib import Path

import pandas as pd
import pytest

from pipeline.build_pl import MANAGEMENT_LINES
from pipeline.controls import run_plan_controls
from pipeline.manifest import build_manifest
from pipeline.registry import build_registry
from pipeline.reissue import reconcile
from pipeline.run import run

ROOT = Path(__file__).resolve().parents[1]
LINES = [name for name, _ in MANAGEMENT_LINES]


def small_pl() -> pd.DataFrame:
    """Два года по одному месяцу (январь): выручка 1000 и 1100, материалы −400 и −500, остальное 0."""
    months = ["2025-01", "2026-01"]
    df = pd.DataFrame(0.0, index=LINES, columns=months)
    df.loc["Выручка"] = [1000.0, 1100.0]
    df.loc["Материалы"] = [-400.0, -500.0]
    for total in ("Валовая прибыль", "EBITDA", "Прибыль от продаж", "Прибыль до налога", "Чистая прибыль"):
        df.loc[total] = [600.0, 600.0]
    df.columns.name = "month"
    return df


def small_plan() -> pd.DataFrame:
    df = pd.DataFrame(0.0, index=LINES, columns=["2026-01"])
    df.loc["Выручка"] = 1200.0
    df.loc["Материалы"] = -450.0
    for total in ("Валовая прибыль", "EBITDA", "Прибыль от продаж", "Прибыль до налога", "Чистая прибыль"):
        df.loc[total] = 750.0
    df.columns.name = "month"
    return df


def small_volumes() -> pd.DataFrame:
    return pd.DataFrame([
        ("2025-01", "А", "факт", 3.0), ("2025-01", "Б", "факт", 1.0),
        ("2026-01", "А", "факт", 2.5), ("2026-01", "Б", "факт", 1.5),
        ("2026-01", "А", "план", 3.0), ("2026-01", "Б", "план", 2.0),
    ], columns=["month", "product", "scenario", "tonnes"])


def val(reg: pd.DataFrame, indicator: str, measure: str, period: str) -> float:
    row = reg[(reg["indicator"] == indicator) & (reg["measure"] == measure) & (reg["period"] == period)]
    assert len(row) == 1, (indicator, measure, period, len(row))
    return float(row["value"].iloc[0])


@pytest.fixture(scope="module")
def small_registry():
    return build_registry(small_pl(), small_plan(), small_volumes())


def test_plan_rows_by_hand(small_registry):
    reg = small_registry
    assert val(reg, "Выручка", "план", "2026-01") == 1200.0
    assert val(reg, "Выручка", "отклонение от плана", "2026-01") == -100.0
    assert val(reg, "Выручка", "отклонение от плана %", "2026-01") == pytest.approx(-8.3)
    assert val(reg, "Материалы", "отклонение от плана", "1М2026") == -50.0       # перерасход — минус
    assert val(reg, "Материалы", "отклонение от плана %", "1М2026") == pytest.approx(-11.1)
    assert val(reg, "Чистая прибыль", "план", "1М2026") == 750.0


def test_tonnes_and_per_tonne_by_hand(small_registry):
    reg = small_registry
    assert val(reg, "Отгрузка, т", "значение", "2026-01") == 4.0
    assert val(reg, "Отгрузка, т · А", "значение", "2026-01") == 2.5
    assert val(reg, "Отгрузка, т", "план", "1М2026") == 5.0
    assert val(reg, "Отгрузка, т", "отклонение от плана", "1М2026") == -1.0
    assert val(reg, "Отгрузка, т", "изменение", "1М2026 к 1М2025") == 0.0
    assert val(reg, "Выручка на тонну", "значение", "1М2026") == 275.0            # 1100 / 4
    assert val(reg, "Выручка на тонну", "значение", "1М2025") == 250.0            # 1000 / 4
    assert val(reg, "Выручка на тонну", "план", "1М2026") == 240.0                # 1200 / 5
    assert val(reg, "Себестоимость на тонну", "значение", "1М2026") == 125.0      # 500 / 4
    assert val(reg, "Себестоимость на тонну", "план", "1М2026") == 90.0           # 450 / 5
    assert val(reg, "Себестоимость на тонну", "отклонение от плана", "1М2026") == 35.0
    values = reg[reg["measure"] == "значение"]
    units = dict(zip(values["indicator"], values["unit"]))
    assert units["Отгрузка, т"] == "т" and units["Выручка на тонну"] == "₽/т"


def test_v2_rows_keep_their_ids():
    """Новые строки дописываются в конец: id строк v2 (на них ссылаются протоколы v1–v2) не сдвигаются."""
    without = build_registry(small_pl())
    with_plan = build_registry(small_pl(), small_plan(), small_volumes())
    head = with_plan.iloc[:len(without)]
    assert head[["id", "indicator", "measure", "period", "value"]].equals(
        without[["id", "indicator", "measure", "period", "value"]])


def budget_rows(rows):
    return pd.DataFrame(rows, columns=["month", "article", "amount"])


def test_plan_controls_pass_on_small_data():
    budget = budget_rows([("2026-01", "Выручка", 1200.0), ("2026-01", "Материалы", -450.0)])
    errors, _ = run_plan_controls(small_pl(), budget, small_volumes())
    assert errors == []


@pytest.mark.parametrize("budget, volumes, needle", [
    ([("2026-01", "Выручка", 1.0), ("2026-01", "Выручка", 2.0)], None, "дважды"),
    ([("2026-01", "Валовая прибыль", 1.0)], None, "не статья"),
    ([("2025-12", "Выручка", 1.0)], None, "нет бюджета"),
    (None, [("2026-01", "А", "факт", -1.0)], "отрицательн"),
    (None, [("2026-01", "А", "факт", 1.0)], "нет тонн"),            # нет факта за 2025-01 и плана
])
def test_plan_controls_catch(budget, volumes, needle):
    b = budget_rows(budget) if budget else budget_rows([("2026-01", "Выручка", 1200.0)])
    v = pd.DataFrame(volumes, columns=["month", "product", "scenario", "tonnes"]) if volumes else small_volumes()
    errors, _ = run_plan_controls(small_pl(), b, v)
    assert any(needle in e for e in errors), errors


def test_manifest_includes_plan_files():
    manifest = build_manifest(ROOT / "data")
    assert {"budget.csv", "volumes.csv"} <= set(manifest["sources"])


@pytest.fixture(scope="module")
def release(tmp_path_factory):
    out = tmp_path_factory.mktemp("out")
    assert run(ROOT / "data", out) == 0
    return out, pd.read_csv(out / "registry.csv", dtype={"period": str}, encoding="utf-8-sig")


def test_full_release_numbers(release):
    out, reg = release
    assert round(val(reg, "Чистая прибыль", "значение", "9М2026") / 1e6, 1) == 619.8
    assert round(val(reg, "Чистая прибыль", "план", "9М2026") / 1e6, 1) == 698.5
    assert round(val(reg, "Выручка", "отклонение от плана", "9М2026") / 1e6, 1) == -46.9
    assert "Все тождества сходятся" in (out / "controls.md").read_text(encoding="utf-8")


def test_full_release_per_tonne_matches_registry(release):
    _, reg = release
    rev = Decimal(str(val(reg, "Выручка", "значение", "9М2026")))
    t = Decimal(str(val(reg, "Отгрузка, т", "значение", "9М2026")))
    assert Decimal(str(val(reg, "Выручка на тонну", "значение", "9М2026"))) == (rev / t).quantize(Decimal("0.01"))


def test_changed_budget_stops_reissue(release, tmp_path):
    out1, _ = release
    data = Path(shutil.copytree(ROOT / "data" / "reissue", tmp_path / "data"))
    b = pd.read_csv(data / "budget.csv", dtype=str, encoding="utf-8-sig")
    b.loc[(b["month"] == "2026-08") & (b["article"] == "Энергия"), "amount"] = "-1.00"
    b.to_csv(data / "budget.csv", index=False, encoding="utf-8-sig", lineterminator="\n")
    out = tmp_path / "out"
    assert run(data, out, previous=out1) == 1
    assert "план и тонны при перевыпуске не меняются" in (out / "controls.md").read_text(encoding="utf-8")


def test_reissue_per_tonne_change_is_explained():
    prev = build_registry(small_pl(), small_plan(), small_volumes())
    pl = small_pl()
    pl.loc["Материалы", "2026-01"] = -510.0
    for total in ("Валовая прибыль", "EBITDA", "Прибыль от продаж", "Прибыль до налога", "Чистая прибыль"):
        pl.loc[total, "2026-01"] = 590.0
    cur = build_registry(pl, small_plan(), small_volumes())
    reasons = pd.DataFrame([("Материалы", "2026-01", "главный технолог", "Поздний счёт поставщика.")],
                           columns=["article", "month", "owner", "cause"])
    _, problems = reconcile(prev.astype({"value": str}), cur, reasons)
    assert problems == []


def test_tonne_formats():
    from pipeline.numbers import format_number
    assert format_number(21363.496, "t") == "21 363"
    assert format_number(1500.5, "t") == "1 501"                     # половина вверх, как в Excel
    assert format_number(212872.35, "kpt") == "212,9"                # ₽/т → тыс. ₽ на тонну
    assert format_number(-1234.4, "t|+") == "−1 234"


def section(page: str, block: str) -> str:
    import re
    m = re.search(rf'<section data-block="{block}">(.*?)</section>', page, re.S)
    assert m, block
    return m.group(1)


def test_report_plan_blocks(release):
    out, _ = release
    page = (out / "index.html").read_text(encoding="utf-8")
    order = [page.index(f'data-block="{b}"') for b in ("kpi_tiles", "plan_deviations", "deviations", "tonnes")]
    assert order == sorted(order), "отклонения от плана — первым блоком после карточек, к прошлому году — вторым"
    plan = section(page, "plan_deviations")
    for article in ("Выручка", "Ремонты", "Прочие доходы и расходы", "Материалы"):
        assert f"<b>{article}</b>" in plan
    assert "Налог на прибыль" not in plan
    assert "Отгрузка в тоннах ниже бюджета" in plan
    assert "Каркасы зданий" in section(page, "tonnes")
    assert "План 9М2026" in section(page, "pl_table")


def test_missing_plan_cause_is_said_plainly(tmp_path):
    data = Path(shutil.copytree(ROOT / "data", tmp_path / "data", ignore=shutil.ignore_patterns("reissue")))
    c = pd.read_csv(data / "commentary.csv", dtype=str, encoding="utf-8-sig")
    c = c[~((c["article"] == "Ремонты") & (c["base"] == "план"))]
    c.to_csv(data / "commentary.csv", index=False, encoding="utf-8-sig", lineterminator="\n")
    out = tmp_path / "out"
    assert run(data, out) == 0
    plan = section((out / "index.html").read_text(encoding="utf-8"), "plan_deviations")
    item = plan[plan.index("<b>Ремонты</b>"):]
    item = item[:item.index("</li>")]
    assert "Причина не установлена" in item
