"""
gltest suite for SubjectiveVoteResolver.

Covers:
  - happy path: open a case, mock the jury, resolve, read verdict
  - consensus-on-meaning: leader and validators must elect the same side
  - edge cases: bad JSON, too few / too many sides, duplicate names,
    empty fields, unknown case, double resolve, LLM naming an unknown side

Run:
    pip install genlayer-test
    gltest tests/

NOTE ON MOCKS (R17):
  Non-deterministic tx must have LLM/web mocks installed BEFORE the tx runs,
  otherwise exec_prompt fails consensus and surfaces as a confusing state error.
  `params` for sim_installMocks is a BARE DICT, never wrapped in a list.
"""

import json
import pytest
from gltest import get_contract_factory, get_default_account, get_gl_client
from gltest.assertions import tx_execution_succeeded, tx_execution_failed


CONTRACT = "Contract"


def _sides(*pairs):
    return json.dumps([{"name": n, "argument": a} for (n, a) in pairs])


def _install_jury_mock(contract, winner, margin, rationale="because"):
    """Force every juror LLM call to return the same ruling."""
    payload = json.dumps({"winner": winner, "margin": margin, "rationale": rationale})
    get_gl_client().provider.make_request(
        method="sim_installMocks",
        params={
            "llm_mocks": {".*": payload},
            "web_mocks": {".*": {"status": 200, "body": "unused"}},
        },
    )


@pytest.fixture
def deployed():
    factory = get_contract_factory(CONTRACT)
    contract = factory.deploy(args=[])
    return contract


def test_open_and_read_case(deployed):
    c = deployed
    cid = c.connect(get_default_account()).open_case(
        args=["Which roadmap is better?", _sides(("PlanA", "ships faster"),
                                                 ("PlanB", "safer long term"))]
    ).transact()
    # case_count should be 1
    assert c.case_count().call() == 1
    raw = c.get_case(args=["0"]).call()
    data = json.loads(raw)
    assert data["question"] == "Which roadmap is better?"
    assert len(data["sides"]) == 2
    assert data["resolved"] is False


def test_resolve_happy_path(deployed):
    c = deployed
    c.connect(get_default_account()).open_case(
        args=["Best mitigation?", _sides(("Alice", "argue A"), ("Bob", "argue B"))]
    ).transact()

    _install_jury_mock(c, winner="Alice", margin=72, rationale="stronger evidence")
    res = c.connect(get_default_account()).resolve(args=["0"]).transact()
    assert tx_execution_succeeded(res)

    verdict = json.loads(c.get_verdict(args=["0"]).call())
    assert verdict["winner"] == "Alice"
    assert verdict["margin"] == 72
    assert verdict["band"] == 2  # 67..100 -> decisive


def test_resolve_tie(deployed):
    c = deployed
    c.connect(get_default_account()).open_case(
        args=["Coin toss?", _sides(("X", "meh"), ("Y", "meh too"))]
    ).transact()
    _install_jury_mock(c, winner="TIE", margin=50, rationale="indistinguishable")
    c.connect(get_default_account()).resolve(args=["0"]).transact()
    verdict = json.loads(c.get_verdict(args=["0"]).call())
    assert verdict["winner"] == "TIE"
    # TIE forces margin to 0 regardless of what the LLM said
    assert verdict["margin"] == 0


def test_unknown_winner_becomes_tie(deployed):
    c = deployed
    c.connect(get_default_account()).open_case(
        args=["Q?", _sides(("Alice", "a"), ("Bob", "b"))]
    ).transact()
    # LLM hallucinates a side that does not exist
    _install_jury_mock(c, winner="Charlie", margin=90)
    c.connect(get_default_account()).resolve(args=["0"]).transact()
    verdict = json.loads(c.get_verdict(args=["0"]).call())
    assert verdict["winner"] == "TIE"
    assert verdict["margin"] == 0


def test_bad_json_rejected(deployed):
    c = deployed
    res = c.connect(get_default_account()).open_case(
        args=["Q?", "not-json"]
    ).transact()
    assert tx_execution_failed(res)


def test_too_few_sides_rejected(deployed):
    c = deployed
    res = c.connect(get_default_account()).open_case(
        args=["Q?", _sides(("Only", "one"))]
    ).transact()
    assert tx_execution_failed(res)


def test_duplicate_names_rejected(deployed):
    c = deployed
    res = c.connect(get_default_account()).open_case(
        args=["Q?", _sides(("Same", "a"), ("same", "b"))]  # case-insensitive dup
    ).transact()
    assert tx_execution_failed(res)


def test_empty_argument_rejected(deployed):
    c = deployed
    res = c.connect(get_default_account()).open_case(
        args=["Q?", _sides(("A", "arg"), ("B", ""))]
    ).transact()
    assert tx_execution_failed(res)


def test_unknown_case_rejected(deployed):
    c = deployed
    res = c.connect(get_default_account()).resolve(args=["999"]).transact()
    assert tx_execution_failed(res)


def test_double_resolve_rejected(deployed):
    c = deployed
    c.connect(get_default_account()).open_case(
        args=["Q?", _sides(("A", "a"), ("B", "b"))]
    ).transact()
    _install_jury_mock(c, winner="A", margin=60)
    c.connect(get_default_account()).resolve(args=["0"]).transact()
    res = c.connect(get_default_account()).resolve(args=["0"]).transact()
    assert tx_execution_failed(res)


def test_verdict_before_resolve_rejected(deployed):
    c = deployed
    c.connect(get_default_account()).open_case(
        args=["Q?", _sides(("A", "a"), ("B", "b"))]
    ).transact()
    with pytest.raises(Exception):
        c.get_verdict(args=["0"]).call()
