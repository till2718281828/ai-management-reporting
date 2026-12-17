"""Инварианты синтетических данных: двойная запись, детерминизм, закрытие счетов результата."""
import hashlib
from pathlib import Path

import pandas as pd
import pytest

from generator.generate import generate

CLOSING_GROUPS = ["20", "26", "44", "90", "91"]


@pytest.fixture(scope="module")
def data(tmp_path_factory):
    out = tmp_path_factory.mktemp("data")
    generate(out)
    journal = pd.read_csv(out / "journal.csv", dtype={"debit": str, "credit": str, "cost_item": str}, encoding="utf-8-sig")
    accounts = pd.read_csv(out / "accounts.csv", dtype={"code": str}, encoding="utf-8-sig")
    mapping = pd.read_csv(out / "mapping.csv", dtype={"account": str, "cost_item": str}, encoding="utf-8-sig")
    journal["month"] = journal["date"].str[:7]
    return out, journal, accounts, mapping


def legs(journal):
    d = journal.assign(account=journal["debit"], side="D", signed=-journal["amount"])
    c = journal.assign(account=journal["credit"], side="C", signed=journal["amount"])
    return pd.concat([d, c], ignore_index=True)


def test_files_written(data):
    out, *_ = data
    for name in ["journal.csv", "accounts.csv", "mapping.csv"]:
        assert (out / name).stat().st_size > 0


def test_double_entry(data):
    """Оборотная ведомость: Дт = Кт по каждому месяцу; суммы в рублях с копейками; счета из плана счетов."""
    _, journal, accounts, _ = data
    lg = legs(journal)
    assert (lg.groupby("month")["signed"].sum().round(2) == 0).all()
    assert (journal["amount"] > 0).all()
    raw = pd.read_csv(data[0] / "journal.csv", dtype=str, encoding="utf-8-sig")["amount"]
    assert raw.str.fullmatch(r"\d+\.\d{2}").all()
    assert (journal["debit"] != journal["credit"]).all()
    known = set(accounts["code"])
    assert set(journal["debit"]) <= known
    assert set(journal["credit"]) <= known
    assert journal["entry_id"].is_unique


def test_period(data):
    _, journal, *_ = data
    months = sorted(journal["month"].unique())
    assert months[0] == "2025-01" and months[-1] == "2026-09" and len(months) == 21


def test_committed_data_is_fresh(data):
    """data/ в репозитории совпадает с прогоном генератора: генератор не правили без перегенерации."""
    out, *_ = data
    repo_data = Path(__file__).resolve().parents[1] / "data"
    for name in ["journal.csv", "accounts.csv", "mapping.csv", "budget.csv", "volumes.csv"]:
        assert (repo_data / name).read_bytes() == (out / name).read_bytes(), name


def test_data_opens_in_excel():
    """Исходники в UTF-8 с BOM: Excel двойным щелчком показывает кириллицу, а не квадраты."""
    repo_data = Path(__file__).resolve().parents[1] / "data"
    for name in ["journal.csv", "accounts.csv", "mapping.csv", "commentary.csv", "budget.csv", "volumes.csv"]:
        assert (repo_data / name).read_bytes().startswith(b"\xef\xbb\xbf"), name


@pytest.mark.parametrize("sub", ["90.09", "91.09"])
def test_result_closed_to_99(data, sub):
    """Финансовый результат от продаж и прочих операций закрывается именно на 99."""
    _, journal, *_ = data
    closing = journal[(journal["debit"] == sub) | (journal["credit"] == sub)]
    counter = set(closing["credit"].where(closing["debit"] == sub, closing["debit"]))
    assert counter == {"99"}
    assert closing["month"].nunique() == 21


def test_deterministic(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    generate(a)
    generate(b)
    for name in ["journal.csv", "accounts.csv", "mapping.csv"]:
        ha = hashlib.sha256((a / name).read_bytes()).hexdigest()
        hb = hashlib.sha256((b / name).read_bytes()).hexdigest()
        assert ha == hb, name


@pytest.mark.parametrize("group", CLOSING_GROUPS)
def test_result_accounts_close_monthly(data, group):
    """Затратные счета и счета 90/91 закрываются помесячно: нулевое сальдо оборотов группы."""
    _, journal, *_ = data
    lg = legs(journal)
    lg = lg[lg["account"].str.split(".").str[0] == group]
    net = lg.groupby("month")["signed"].sum().round(2)
    assert (net == 0).all(), net[net != 0]


def test_vat_rates(data):
    """НДС: 20 % в 2025, 22 % с 2026 (425-ФЗ от 28.11.2025)."""
    _, journal, *_ = data
    journal = journal.assign(year=journal["date"].str[:4])
    for year, rate in [("2025", 0.20), ("2026", 0.22)]:
        j = journal[journal["year"] == year]
        gross = j.loc[j["credit"] == "90.01", "amount"].sum()
        vat = j.loc[j["debit"] == "90.03", "amount"].sum()
        assert vat / (gross - vat) == pytest.approx(rate, abs=1e-4)


def test_every_result_leg_mapped(data):
    _, journal, accounts, mapping = data
    pl_accounts = set(accounts.loc[accounts["type"] == "pl", "code"])
    lg = legs(journal).fillna({"cost_item": ""})
    lg = lg[lg["account"].isin(pl_accounts)]
    keys = set(zip(mapping["account"], mapping["side"], mapping["cost_item"].fillna("")))
    missing = {k for k in zip(lg["account"], lg["side"], lg["cost_item"]) if k not in keys}
    assert not missing


def test_stories(data):
    """Сюжеты для отклонений: рост ремонтов в 2026, скачок доли материалов в 2026-07."""
    _, journal, *_ = data
    rep = journal[(journal["debit"] == "20") & (journal["cost_item"] == "Ремонты")]
    by_month = rep.groupby("month")["amount"].sum()
    avg_2025 = by_month[by_month.index.str.startswith("2025")].mean()
    assert by_month["2026-08"] > 1.5 * avg_2025

    rev = journal[journal["credit"] == "90.01"].groupby("month")["amount"].sum() - \
        journal[journal["debit"] == "90.03"].groupby("month")["amount"].sum()
    mat = journal[(journal["debit"] == "20") & (journal["cost_item"] == "Материалы")] \
        .groupby("month")["amount"].sum()
    share = mat / rev
    others = share.drop("2026-07")
    assert share["2026-07"] > others.max() + 0.04


# --- v3: бюджет и тонны --------------------------------------------------------------------------

JOURNAL_V2_SHA256 = {  # журнал v2.0.1 (коммит 67f1e05): числа v1–v2 не меняются
    "journal.csv": "ded6cccb18976445535563ddd27640e98b6819da87259b2f087dbdbf071f0e05",
    "reissue/journal.csv": "d96e22f6eaf497847d05fe3a9ad248b020f79fa305f4473300178f640c0817e7",
}
BUDGET_ARTICLES = ["Выручка", "Материалы", "Персонал производства", "Энергия", "Ремонты",
                   "Прочие производственные", "Коммерческие расходы", "Управленческие расходы",
                   "Амортизация", "Проценты", "Прочие доходы и расходы", "Налог на прибыль"]


@pytest.mark.parametrize("name", list(JOURNAL_V2_SHA256))
def test_journal_unchanged_since_v2(data, name):
    out, *_ = data
    assert hashlib.sha256((out / name).read_bytes()).hexdigest() == JOURNAL_V2_SHA256[name]


@pytest.mark.parametrize("name", ["budget.csv", "volumes.csv"])
def test_plan_and_tonnes_same_in_reissue(data, name):
    """План утверждён, тонны — отдельный учёт: при перевыпуске не меняются."""
    out, *_ = data
    assert (out / name).read_bytes() == (out / "reissue" / name).read_bytes()


def test_budget_shape(data):
    out, *_ = data
    b = pd.read_csv(out / "budget.csv", dtype={"month": str}, encoding="utf-8-sig")
    assert sorted(b["month"].unique()) == [f"2026-{m:02d}" for m in range(1, 13)]
    assert set(b["article"]) == set(BUDGET_ARTICLES)
    assert not b.duplicated(["month", "article"]).any()
    raw = pd.read_csv(out / "budget.csv", dtype=str, encoding="utf-8-sig")["amount"]
    assert raw.str.fullmatch(r"-?\d+\.\d{2}").all()
    signs = b.groupby("article")["amount"].apply(lambda s: set((s > 0).tolist()))
    assert signs["Выручка"] == {True}
    for art in BUDGET_ARTICLES[1:10]:
        assert signs[art] == {False}, art


def test_budget_story(data):
    """Бюджет: выручка выше факта (рост +10 % против +8 %), прокат по цене 2025, без списания."""
    out, journal, *_ = data
    b = pd.read_csv(out / "budget.csv", dtype={"month": str}, encoding="utf-8-sig")
    rev = journal[journal["credit"] == "90.01"].groupby("month")["amount"].sum() - \
        journal[journal["debit"] == "90.03"].groupby("month")["amount"].sum()
    fact_9m = rev[[f"2026-{m:02d}" for m in range(1, 10)]].sum()
    plan = b[b["article"] == "Выручка"].set_index("month")["amount"]
    plan_9m = plan[[f"2026-{m:02d}" for m in range(1, 10)]].sum()
    assert 1.005 < plan_9m / fact_9m < 1.05
    mat = -b[b["article"] == "Материалы"].set_index("month")["amount"]
    assert ((mat / plan).round(3) == 0.54).all()


def test_volumes_shape_and_price(data):
    """Тонны по трём видам; факт 2025-01..2026-09, план 2026; выручка на тонну 180–240 тыс. ₽ каждый месяц."""
    out, journal, *_ = data
    v = pd.read_csv(out / "volumes.csv", dtype={"month": str}, encoding="utf-8-sig")
    raw = pd.read_csv(out / "volumes.csv", dtype=str, encoding="utf-8-sig")["tonnes"]
    assert raw.str.fullmatch(r"\d+\.\d{3}").all()
    assert set(v["product"]) == {"Каркасы зданий", "Опоры", "Ёмкости"}
    fact = v[v["scenario"] == "факт"].groupby("month")["tonnes"].sum()
    plan_t = v[v["scenario"] == "план"].groupby("month")["tonnes"].sum()
    assert list(fact.index) == sorted(journal["month"].unique())
    assert list(plan_t.index) == [f"2026-{m:02d}" for m in range(1, 13)]
    rev = journal[journal["credit"] == "90.01"].groupby("month")["amount"].sum() - \
        journal[journal["debit"] == "90.03"].groupby("month")["amount"].sum()
    price = rev / fact
    assert price.between(180_000, 240_000).all(), price
    b = pd.read_csv(out / "budget.csv", dtype={"month": str}, encoding="utf-8-sig")
    plan_rev = b[b["article"] == "Выручка"].set_index("month")["amount"]
    assert (plan_rev / plan_t).between(180_000, 240_000).all()


def test_plan_files_deterministic(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    generate(a)
    generate(b)
    for name in ["budget.csv", "volumes.csv"]:
        assert (a / name).read_bytes() == (b / name).read_bytes(), name
