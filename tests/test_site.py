"""Сайт выпуска: подсказки у чисел отчёта, экскурсия по пути одного числа, протоколы в HTML."""
import html
import json
import re
import shutil
from pathlib import Path

import pandas as pd
import pytest

from pipeline.numbers import mln
from pipeline.run import run
from pipeline.site import build_site, md_to_html, render_tour
from verifier.recompute import main as recompute

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def releases(tmp_path_factory):
    base = tmp_path_factory.mktemp("site")
    out, out2 = base / "output", base / "output-v2"
    assert run(ROOT / "data", out) == 0
    assert run(ROOT / "data" / "reissue", out2, previous=out) == 0
    assert recompute(["--data", str(ROOT / "data"), "--out", str(out)]) == 0
    assert recompute(["--data", str(ROOT / "data" / "reissue"), "--out", str(out2), "--previous", str(out),
                      "--previous-data", str(ROOT / "data")]) == 0
    return base, out, out2


def _registry(out: Path) -> pd.DataFrame:
    return pd.read_csv(out / "registry.csv", dtype={"period": str}, encoding="utf-8-sig")


def _hints(page: str) -> dict:
    found = re.search(r"const HINTS = (\{.*?\});", page, flags=re.S)
    assert found, "в отчёте нет карты подсказок"
    return json.loads(found.group(1))


def test_every_number_has_hint(releases):
    """У каждого числа отчёта подсказка: строка реестра, показатель, мера, период, источник."""
    _, out, out2 = releases
    for release in (out, out2):
        page = (release / "index.html").read_text(encoding="utf-8")
        registry = _registry(release).set_index("id")
        hints = _hints(page)
        ids = set(re.findall(r'data-r="([^"]*)"', page))
        assert ids and ids <= set(hints), sorted(ids - set(hints))[:5]
        for rid, hint in hints.items():
            row = registry.loc[rid]
            for part in (rid, row["indicator"], row["measure"], row["period"], row["source"]):
                assert str(part) in hint, (rid, part, hint)


def test_hints_name_block_formula(releases):
    _, out, _ = releases
    page = (out / "index.html").read_text(encoding="utf-8")
    formulas = json.loads(re.search(r"const FORMULAS = (\{.*?\});", page, flags=re.S).group(1))
    blocks = set(re.findall(r'<section data-block="([^"]*)"', page))
    assert blocks <= set(formulas), blocks - set(formulas)


def test_tour_numbers_come_from_registry(releases, tmp_path):
    """Подмена значения в реестре меняет страницу экскурсии: числа берутся из реестра, а не вписаны."""
    _, out, out2 = releases
    page = render_tour(out, ROOT / "data", out2)
    net = _registry(out).query("indicator == 'Чистая прибыль' and measure == 'значение' and period == '9М2026'")
    value = float(net["value"].iloc[0])
    assert mln(value) in page

    fake = tmp_path / "fake"
    shutil.copytree(out, fake)
    reg = _registry(fake)
    reg.loc[net.index[0], "value"] = value + 123_400_000
    reg.to_csv(fake / "registry.csv", index=False, encoding="utf-8-sig")
    changed = render_tour(fake, ROOT / "data", out2)
    assert mln(value + 123_400_000) in changed and mln(value) not in changed


def test_tour_steps_have_executor(releases):
    _, out, out2 = releases
    page = render_tour(out, ROOT / "data", out2)
    steps = re.findall(r'<li class="step".*?</li>', page, flags=re.S)
    assert len(steps) == 9
    for step in steps:
        assert re.search(r'class="who"[^>]*>(Человек|Программа|ИИ-агент|Программа и ИИ-агент|'
                         r'Программа и владелец статьи)<', step), step[:200]



def test_tour_quotes_real_verifier_message(releases, tmp_path):
    """Фраза экскурсии о ручной правке карточки совпадает с тем, что пишет слепая проверка на такой правке."""
    _, out, out2 = releases
    page = render_tour(out, ROOT / "data", out2)
    quoted = re.search(r"протокол напишет: «(.*?)»", page)
    assert quoted, "в экскурсии нет цитаты протокола"
    broken = tmp_path / "broken"
    assert run(ROOT / "data", broken, inject_error=True) == 0
    assert recompute(["--data", str(ROOT / "data"), "--out", str(broken)]) == 1
    protocol = (broken / "verification.md").read_text(encoding="utf-8")
    assert html.unescape(quoted.group(1)) in protocol


def test_site_links_resolve(releases):
    base, out, out2 = releases
    site = base / "site"
    build_site(out, ROOT / "data", site, reissue=out2)
    for page in ("tour/index.html", "controls.html", "verification.html", "reissue/controls.html",
                 "reissue/verification.html", "index.html", "reissue/index.html"):
        assert (site / page).exists(), page
    tour = site / "tour" / "index.html"
    links = re.findall(r'href="([^"]+)"', tour.read_text(encoding="utf-8"))
    local = [link for link in links if not link.startswith(("http://", "https://", "#"))]
    assert local
    for link in local:
        assert (tour.parent / link.split("#")[0]).resolve().exists(), link


def test_md_to_html():
    page = md_to_html("# Протокол\n\n**Вердикт: можно** — да.\n\n- пункт `код`\n  - вложенный\n\n"
                      "| A | B |\n|---|---:|\n| x | 1 |\n", "Протокол")
    assert "<h1>Протокол</h1>" in page
    assert "<strong>Вердикт: можно</strong>" in page and "**" not in page
    assert "<code>код</code>" in page and "<li>вложенный</li>" in page
    assert "<td>x</td>" in page and "|---" not in page
