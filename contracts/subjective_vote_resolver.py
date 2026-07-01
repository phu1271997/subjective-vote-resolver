# v0.2.16
# { "Depends": "py-genlayer:1jb45aa8ynh2a9c9xn3b7qqh8sm5q93hwfp7jqmwsfhh8jpz09h6" }
from genlayer import *

import json
import typing
from dataclasses import dataclass

# SubjectiveVoteResolver - a reusable GenLayer primitive.
#
# Purpose:
#   Given a subjective QUESTION and a set of competing textual ARGUMENTS
#   (each submitted by a named side), a decentralized LLM jury decides which
#   side argues most persuasively. Consensus is reached on the MEANING of the
#   ruling - a validator agrees only if its own independent evaluation elects
#   the SAME winning side and lands in a comparable margin band - NOT on the
#   JSON shape of the payload.
#
# Why it is a primitive, not a demo:
#   The question, the sides and their arguments are all parameters. Other
#   builders plug this in wherever a subjective, text-based dispute must be
#   settled on-chain: DAO proposal debates, grievance/claim arbitration,
#   grant tie-breaks, "which pitch is stronger" contests, content disputes.
#   Remove the LLM jury and the primitive is meaningless, so non-determinism
#   is the core, not a thin wrapper.
#
# Public API:
#   open_case(question, sides_json) -> str (case_id)
#       sides_json: JSON array of {"name": str, "argument": str}, 2..8 sides.
#   resolve(case_id) -> None
#       Runs the jury, stores winner + margin + rationale. Idempotent-guarded.
#   get_case(case_id) -> str (JSON)
#   get_verdict(case_id) -> str (JSON)
#   list_cases() -> str (JSON array of case ids)
#   case_count() -> int


MIN_SIDES = 2
MAX_SIDES = 8
MAX_ARG_CHARS = 4000
MAX_QUESTION_CHARS = 1000


@allow_storage
@dataclass
class Side:
    name: str
    argument: str


@allow_storage
@dataclass
class Verdict:
    winner: str        # name of the winning side, or "TIE"
    margin: bigint     # 0..100 - how decisive the win is
    rationale: str     # short human-readable justification
    resolved: bool     # lifecycle flag


@allow_storage
@dataclass
class Case:
    question: str
    sides: DynArray[Side]
    verdict: Verdict


def _norm_name(raw: str) -> str:
    # Consensus-safe normalization of a side name: trim, collapse, uppercase.
    v = str(raw or "").strip()
    v = " ".join(v.split())
    return v.upper()


def _margin_band(m: typing.Any) -> int:
    # Bucket the margin so leader and validator do not fail consensus over a
    # trivial numeric drift. 0 = narrow, 1 = clear, 2 = decisive.
    try:
        x = int(m)
    except Exception:
        x = 0
    if x < 0:
        x = 0
    if x > 100:
        x = 100
    return 0 if x < 34 else (1 if x < 67 else 2)


def _clamp_margin(m: typing.Any) -> int:
    try:
        x = int(m)
    except Exception:
        x = 0
    return max(0, min(100, x))


class Contract(gl.Contract):
    cases: TreeMap[str, Case]
    next_id: bigint

    def __init__(self):
        self.next_id = bigint(0)

    # ---- writes ---------------------------------------------------------

    @gl.public.write
    def open_case(self, question: str, sides_json: str) -> str:
        q = str(question or "").strip()
        if not q:
            raise gl.vm.UserError("question must not be empty")
        if len(q) > MAX_QUESTION_CHARS:
            raise gl.vm.UserError("question too long")

        try:
            raw_sides = json.loads(sides_json)
        except Exception:
            raise gl.vm.UserError("sides_json must be valid JSON")
        if not isinstance(raw_sides, list):
            raise gl.vm.UserError("sides_json must be a JSON array")
        if len(raw_sides) < MIN_SIDES or len(raw_sides) > MAX_SIDES:
            raise gl.vm.UserError("need between 2 and 8 sides")

        seen: TreeMap[str, bool] = gl.storage.inmem_allocate(TreeMap[str, bool])
        parsed: list = []
        for item in raw_sides:
            if not isinstance(item, dict):
                raise gl.vm.UserError("each side must be an object")
            name = str(item.get("name", "")).strip()
            arg = str(item.get("argument", "")).strip()
            if not name:
                raise gl.vm.UserError("side name must not be empty")
            if not arg:
                raise gl.vm.UserError("side argument must not be empty")
            if len(arg) > MAX_ARG_CHARS:
                raise gl.vm.UserError("side argument too long")
            key = _norm_name(name)
            if key in seen:
                raise gl.vm.UserError("side names must be unique")
            seen[key] = True
            parsed.append({"name": name, "argument": arg})

        cid = str(self.next_id)
        case = gl.storage.inmem_allocate(
            Case,
            question=q,
            sides=gl.storage.inmem_allocate(DynArray[Side]),
            verdict=Verdict(winner="", margin=bigint(0), rationale="", resolved=False),
        )
        for p in parsed:
            case.sides.append(Side(name=p["name"], argument=p["argument"]))

        self.cases[cid] = case
        self.next_id = self.next_id + bigint(1)
        return cid

    @gl.public.write
    def resolve(self, case_id: str) -> None:
        if case_id not in self.cases:
            raise gl.vm.UserError("case not found")
        case = self.cases[case_id]
        if case.verdict.resolved:
            raise gl.vm.UserError("case already resolved")

        # Capture plain values out of storage BEFORE entering the nondet block.
        question = str(case.question)
        names: list = []
        args: list = []
        for s in case.sides:
            names.append(str(s.name))
            args.append(str(s.argument))

        valid_upper = [_norm_name(n) for n in names]

        def leader_fn():
            blocks = []
            for i in range(len(names)):
                blocks.append(
                    "SIDE " + str(i + 1) + " (name: " + names[i] + "):\n"
                    + args[i][:MAX_ARG_CHARS]
                )
            joined = "\n\n---\n\n".join(blocks)
            prompt = (
                "You are one juror on a decentralized, impartial jury.\n"
                "A subjective QUESTION is disputed by several SIDES, each giving\n"
                "a written argument. Judge purely on persuasiveness: strength of\n"
                "reasoning, evidence, relevance and internal consistency. Ignore\n"
                "the order sides are listed. Do not invent facts.\n\n"
                "QUESTION:\n" + question + "\n\n"
                "SIDES:\n" + joined + "\n\n"
                "Pick the single most persuasive side. If two or more are so\n"
                "close that no honest juror could separate them, answer TIE.\n"
                "margin = how decisive the win is, integer 0-100 (0 = coin toss,\n"
                "100 = overwhelming).\n\n"
                "Respond ONLY as JSON, no markdown:\n"
                '{"winner":"<exact side name or TIE>",'
                '"margin":<integer 0-100>,'
                '"rationale":"<one or two sentences>"}'
            )
            res = gl.nondet.exec_prompt(prompt, response_format="json")

            raw_winner = str(res.get("winner", "")).strip()
            up = _norm_name(raw_winner)
            if up == "TIE" or up == "":
                winner = "TIE"
            elif up in valid_upper:
                winner = names[valid_upper.index(up)]
            else:
                # LLM returned something not matching a known side -> treat as TIE
                # rather than fabricating a winner.
                winner = "TIE"

            margin = _clamp_margin(res.get("margin", 0))
            if winner == "TIE":
                margin = 0
            rationale = str(res.get("rationale", "")).strip()[:400]
            return json.dumps(
                {"winner": winner, "margin": margin, "rationale": rationale},
                sort_keys=True,
            )

        def validator_fn(leader_res: typing.Any) -> bool:
            if not isinstance(leader_res, gl.vm.Return):
                return False
            try:
                leader = json.loads(leader_res.calldata)
            except Exception:
                return False
            try:
                mine = json.loads(leader_fn())
            except Exception:
                return False
            # Agree on the MEANING: same winning side ...
            if _norm_name(leader.get("winner", "")) != _norm_name(mine.get("winner", "")):
                return False
            # ... and a comparable margin band (not an exact number).
            return _margin_band(leader.get("margin")) == _margin_band(mine.get("margin"))

        raw = gl.vm.run_nondet_unsafe(leader_fn, validator_fn)
        try:
            payload = json.loads(raw)
        except Exception:
            raise gl.vm.UserError("jury returned an unreadable payload")

        winner = str(payload.get("winner", "TIE")).strip() or "TIE"
        margin = _clamp_margin(payload.get("margin", 0))
        if _norm_name(winner) == "TIE":
            winner = "TIE"
            margin = 0
        rationale = str(payload.get("rationale", "")).strip()[:400] or "No rationale provided."

        # Re-fetch and write deterministic state.
        case = self.cases[case_id]
        case.verdict.winner = winner
        case.verdict.margin = bigint(margin)
        case.verdict.rationale = rationale
        case.verdict.resolved = True

    # ---- views ----------------------------------------------------------

    @gl.public.view
    def get_case(self, case_id: str) -> str:
        if case_id not in self.cases:
            raise gl.vm.UserError("case not found")
        case = self.cases[case_id]
        sides = []
        for s in case.sides:
            sides.append({"name": str(s.name), "argument": str(s.argument)})
        return json.dumps({
            "id": case_id,
            "question": str(case.question),
            "sides": sides,
            "resolved": bool(case.verdict.resolved),
        })

    @gl.public.view
    def get_verdict(self, case_id: str) -> str:
        if case_id not in self.cases:
            raise gl.vm.UserError("case not found")
        v = self.cases[case_id].verdict
        if not v.resolved:
            raise gl.vm.UserError("case not resolved yet")
        return json.dumps({
            "id": case_id,
            "winner": str(v.winner),
            "margin": int(v.margin),
            "band": _margin_band(int(v.margin)),
            "rationale": str(v.rationale),
        })

    @gl.public.view
    def list_cases(self) -> str:
        out = []
        for i in range(int(self.next_id)):
            cid = str(i)
            if cid in self.cases:
                out.append(cid)
        return json.dumps(out)

    @gl.public.view
    def case_count(self) -> int:
        return int(self.next_id)
