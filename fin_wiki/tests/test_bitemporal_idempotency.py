# -*- coding: utf-8 -*-
"""双时态可见性与 DAG 幂等落账的回归测试。"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import fin_wiki.dag as dag
from fin_wiki import (
    FactCandidate,
    FirstOrderDiffEq,
    Node,
    SourceSpan,
    TemporalFactStore,
)

UTC = timezone.utc
DOC = "年报第4.2节：2021年营业收入为1000万元，2022年修订为1200万元。"


def _span(text: str) -> SourceSpan:
    i = DOC.index(text)
    return SourceSpan(doc_id="annual-report", doc_version="v1",
                      start=i, end=i + len(text), text=text)


def _cand(value, valid_from, valid_to, text):
    return FactCandidate(entity="示例公司", key="营业收入", value=Decimal(value),
                         unit="万元", valid_from=valid_from, valid_to=valid_to,
                         source=_span(text))


def test_early_fact_stays_visible_after_later_revision():
    """2021 年事实 + 2022 年修订：2021 年在其有效期内必须查得到。"""
    store = TemporalFactStore()
    f1 = store.commit(
        _cand("1000", date(2021, 1, 1), date(2021, 12, 31), "2021年营业收入为1000万元"),
        recorded_at=datetime(2021, 6, 1, tzinfo=UTC))
    f2 = store.commit(
        _cand("1200", date(2022, 1, 1), date(2022, 12, 31), "2022年修订为1200万元"),
        recorded_at=datetime(2022, 6, 1, tzinfo=UTC), supersedes=f1.fact_id)

    # 修订录入之后查 2021 年：仍是 2021 年那条
    got = store.get("示例公司", "营业收入", as_of=date(2021, 6, 1),
                    knowledge_at=datetime(2022, 12, 31, tzinfo=UTC))
    assert got.fact_id == f1.fact_id
    assert got.value == Decimal("1000")

    # 查 2022 年：是修订那条
    got2 = store.get("示例公司", "营业收入", as_of=date(2022, 6, 1),
                     knowledge_at=datetime(2022, 12, 31, tzinfo=UTC))
    assert got2.fact_id == f2.fact_id
    assert got2.value == Decimal("1200")

    # 修订录入之前查 2021 年：还是 2021 年那条
    got3 = store.get("示例公司", "营业收入", as_of=date(2021, 6, 1),
                     knowledge_at=datetime(2021, 12, 31, tzinfo=UTC))
    assert got3.fact_id == f1.fact_id


def test_same_period_correction_still_hides_old_value():
    """同一有效期的修正仍然遮住旧值（双时态语义不变）。"""
    store = TemporalFactStore()
    old = store.commit(
        _cand("1000", date(2023, 1, 1), None, "2021年营业收入为1000万元"),
        recorded_at=datetime(2023, 1, 2, tzinfo=UTC))
    new = store.commit(
        _cand("1200", date(2023, 1, 1), None, "2022年修订为1200万元"),
        recorded_at=datetime(2024, 1, 2, tzinfo=UTC), supersedes=old.fact_id)
    assert store.value("示例公司", "营业收入", as_of=date(2023, 6, 1),
                       knowledge_at=datetime(2023, 12, 31, tzinfo=UTC)) == Decimal("1000")
    assert store.value("示例公司", "营业收入", as_of=date(2023, 6, 1),
                       knowledge_at=datetime(2024, 12, 31, tzinfo=UTC)) == Decimal("1200")


def _dag_setup():
    store = TemporalFactStore()
    store.commit(
        FactCandidate(entity="设备", key="价值", value=Decimal("1000"), unit="万元",
                      valid_from=date(2023, 1, 1), source=_span("2021年营业收入为1000万元")),
        recorded_at=datetime(2023, 1, 2, tzinfo=UTC))
    nodes = {
        "A0": Node(name="A0", kind="fact", entity="设备", key="价值"),
        "第一期": Node(name="第一期", kind="operator", op=FirstOrderDiffEq(),
                       inputs={"A_prev": "A0"},
                       params={"lam": Decimal("1.10"), "theta": Decimal("-50")},
                       formula="A1=1.10*A0-50"),
    }
    return store, nodes


def test_same_computation_is_recorded_once(monkeypatch):
    """同一输入重复执行不得重复落账；幂等键不依赖时钟精度。"""
    store, nodes = _dag_setup()
    engine = dag.ExecutionEngine(store, nodes)
    base = datetime(2024, 5, 1, 12, 0, 0, tzinfo=UTC)
    counter = {"n": 0}

    def fake_utcnow():
        counter["n"] += 1
        return base + timedelta(seconds=counter["n"])

    monkeypatch.setattr(dag, "utcnow", fake_utcnow)
    r1 = engine.run("第一期", as_of=date(2023, 6, 1))
    r2 = engine.run("第一期", as_of=date(2023, 6, 1))
    assert r1.value == r2.value == Decimal("1050.00")
    assert len(store.derived()) == 1
    assert store.derived()[0].derived_id == "D000001"


def test_different_as_of_is_recorded_separately():
    """业务时点变了就是另一次计算，各记一条。"""
    store, nodes = _dag_setup()
    engine = dag.ExecutionEngine(store, nodes)
    engine.run("第一期", as_of=date(2023, 6, 1))
    engine.run("第一期", as_of=date(2023, 12, 31))
    assert len(store.derived()) == 2
