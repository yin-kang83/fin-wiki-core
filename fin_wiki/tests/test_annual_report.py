# -*- coding: utf-8 -*-
"""年报披露适配器测试：采用/未采用/多种措辞/冲突。"""

from __future__ import annotations

import ast
import re
from datetime import date
from pathlib import Path

import pytest

import fin_wiki.annual_report as annual_report
from fin_wiki import MissingParameterError, RuleVersion
from fin_wiki.annual_report import AnnualReportDisclosureExtractor, evaluate_text


def rules():
    return [
        RuleVersion("CAS21", "2018", date(2018, 1, 1), date(2020, 12, 31), "旧租赁", "CAS21-2018"),
        RuleVersion("CAS21", "2021", date(2021, 1, 1), None, "新租赁", "CAS21-2021",
                    transition="retrospective"),
    ]


@pytest.mark.parametrize("text", [
    "本公司自2021年1月1日起执行新租赁准则，对会计政策进行了调整。",
    "公司自2021年1月1日起实施新租赁准则。",
    "本公司自2021年1月1日起施行新租赁准则。",
    "本公司于2021年1月1日首次执行新租赁准则。",
    "本集团自2021年1月1日开始按照新修订的租赁准则进行会计处理。",
])
def test_adopted_variants(text):
    ev = AnnualReportDisclosureExtractor({2021: "2021"}).extract(text)
    assert ev.status == "adopted" and ev.version == "2021" and ev.adopted_year == 2021


def test_adopted_2021_is_timely():
    ev, finding = evaluate_text(
        "本公司自2021年1月1日起执行新租赁准则，对会计政策进行了调整。",
        ticker="000001", company="某公司", standard_id="CAS21",
        period_start=date(2021, 1, 1), period_end=date(2021, 12, 31),
        source="2021年年报-会计政策", version_by_year={2021: "2021"},
        old_version="2018", rules=rules(),
    )
    assert ev.status == "adopted" and ev.version == "2021"
    assert finding.status == "一致"


def test_not_adopted_in_2021_is_late():
    ev, finding = evaluate_text(
        "公司尚未执行新租赁准则，仍按原租赁准则核算。",
        ticker="000002", company="某公司", standard_id="CAS21",
        period_start=date(2021, 1, 1), period_end=date(2021, 12, 31),
        source="2021年年报-会计政策", version_by_year={2021: "2021"},
        old_version="2018", rules=rules(),
    )
    assert ev.status == "not_adopted" and ev.version == "2018"
    assert finding.status == "疑似未及时采用"


def test_multiple_years_are_rejected_not_guessed():
    with pytest.raises(MissingParameterError):
        AnnualReportDisclosureExtractor({2019: "2019", 2021: "2021"}).extract(
            "子公司自2019年1月1日起执行新租赁准则；本公司自2021年1月1日起执行新租赁准则。")


def test_other_standard_is_not_lease_adoption():
    with pytest.raises(MissingParameterError):
        AnnualReportDisclosureExtractor({2021: "2021"}).extract(
            "本公司自2021年1月1日起首次执行新收入准则。公司尚未执行新租赁准则。")


def test_subsidiary_2021_does_not_override_company_2019():
    with pytest.raises(MissingParameterError):
        AnnualReportDisclosureExtractor({2019: "2019", 2021: "2021"}).extract(
            "本公司自2019年1月1日起执行新租赁准则；子公司自2021年1月1日起执行新租赁准则。")


def test_no_disclosure_is_rejected():
    with pytest.raises(MissingParameterError):
        AnnualReportDisclosureExtractor({2021: "2021"}).extract("本报告不涉及租赁准则。")


def test_not_adopted_marker_with_old_version_still_returns_not_adopted():
    """回归：删掉不可达的重复分支后，明确“未执行”仍优先返回 not_adopted。"""
    ev = AnnualReportDisclosureExtractor({2021: "2021"}, old_version="2018").extract(
        "本公司未执行新租赁准则，仍按原租赁准则核算。"
    )
    assert ev.status == "not_adopted"
    assert ev.version == "2018"
    assert ev.adopted_year is None


def test_no_adoption_year_and_no_marker_raises_missing_parameter():
    """回归：既无采用年份也无未采用标记 → MissingParameterError。"""
    with pytest.raises(MissingParameterError):
        AnnualReportDisclosureExtractor({2021: "2021"}).extract("本报告不涉及租赁准则。")


def test_extract_keeps_only_one_not_adopted_branch():
    """回归：extract() 里只允许有一处 NOT_ADOPTED 分支（原先第 2 处是不可达死代码）。"""
    tree = ast.parse(Path(annual_report.__file__).read_text(encoding="utf-8"))
    loops = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.For)
        and isinstance(node.iter, ast.Attribute)
        and node.iter.attr == "NOT_ADOPTED"
    ]
    assert len(loops) == 1


def test_module_docstring_has_no_dangling_script_reference():
    """回归：模块 docstring 不得承诺仓库里不存在的脚本。"""
    doc = annual_report.__doc__ or ""
    assert "不负责下载年报" in doc
    repo_root = Path(__file__).resolve().parents[2]
    for ref in re.findall(r"scripts/[A-Za-z0-9_./-]+[.]py", doc):
        assert (repo_root / ref).exists(), f"docstring 引用了仓库内不存在的脚本：{ref}"
