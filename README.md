# SubjectiveVoteResolver

A reusable **GenLayer Intelligent Contract primitive** that settles subjective,
text-based disputes on-chain using a decentralized LLM jury.

Given a subjective **question** and a set of competing **arguments** (each from a
named side), the network's validators each act as an impartial juror, read every
argument, and independently decide which side is most persuasive. The contract
reaches consensus on the **meaning** of that ruling — *which side won and how
decisively* — not on the JSON shape of any single juror's answer.

> This is a standalone contract-primitive intended for the GenLayer portal
> **Intelligent Contracts** contribution type. It has no frontend by design.

---

## Why this is a primitive, not a demo

Everything is parameterized: the question, the sides, and their arguments are all
inputs. Other builders plug it in wherever a subjective, argument-based decision
must be made trustlessly:

- DAO proposal debates ("which proposal is better argued?")
- Grievance / claim arbitration between two parties
- Grant tie-breaks when two applicants score equally on hard metrics
- "Which pitch / design rationale is stronger" contests
- Content or moderation disputes decided on argument quality

Remove the LLM jury and the primitive is meaningless — **non-determinism is the
core**, not a thin wrapper around one prompt.

---

## How consensus is used (the important part)

The heart of the contract is a **custom validator** run via
`gl.vm.run_nondet_unsafe(leader_fn, validator_fn)`:

1. **`leader_fn`** fetches nothing external it doesn't need — it builds a jury
   prompt from the case, asks its LLM to elect the single most persuasive side
   (or `TIE`) with an integer `margin` (0–100), and **normalizes** the answer:
   - The winner is matched back to a real side name (case-insensitive, whitespace
     collapsed). If the LLM names a side that doesn't exist, it is treated as
     `TIE` rather than fabricating a winner.
   - Only the **decision** (winner + margin + short rationale) is emitted as the
     consensus payload — free-form prose is not part of what gets compared.

2. **`validator_fn`** re-runs the same evaluation on its own diverse LLM and
   agrees **only if**:
   - it elects the **same winning side** (normalized), **and**
   - its margin falls in the **same band** (`narrow` / `clear` / `decisive`), so
     jurors don't fail consensus over a trivial numeric drift (e.g. 71 vs 74).

This is consensus on the **meaning of the verdict**, not a format check. Two
jurors that reach different winners can never both pass.

---

## Public API

| Method | Kind | Description |
|---|---|---|
| `open_case(question: str, sides_json: str) -> str` | write | Create a case. `sides_json` is a JSON array of `{"name","argument"}` (2–8 sides, unique names). Returns the `case_id`. |
| `resolve(case_id: str) -> None` | write | Run the LLM jury and store the verdict. Guarded against double-resolve. |
| `get_case(case_id: str) -> str` | view | JSON: question, sides, resolved flag. |
| `get_verdict(case_id: str) -> str` | view | JSON: winner, margin (0–100), band (0/1/2), rationale. Errors if unresolved. |
| `list_cases() -> str` | view | JSON array of case ids. |
| `case_count() -> int` | view | Number of cases created. |

### Example

```python
sides = '[{"name":"PlanA","argument":"Ship in Q2, capture the market early."},' \
        ' {"name":"PlanB","argument":"Ship in Q4 with audited security."}]'

cid = contract.open_case("Which roadmap should we adopt?", sides)  # -> "0"
contract.resolve(cid)
print(contract.get_verdict(cid))
# {"id":"0","winner":"PlanB","margin":68,"band":2,"rationale":"..."}
```

---

## State design

- `cases: TreeMap[str, Case]` — string keys (calldata maps are string-keyed).
- `Case { question: str, sides: DynArray[Side], verdict: Verdict }` — all
  `@allow_storage @dataclass` structs.
- `Verdict.resolved: bool` gives each case an explicit lifecycle
  (`open -> resolved`), enforced by the double-resolve guard.
- All persisted integers use `bigint` (margin), never `int`/`u256`.

### Edge cases handled (each raises `gl.vm.UserError`)

- `sides_json` not valid JSON / not an array
- fewer than 2 or more than 8 sides
- empty question, empty side name, empty argument, over-long fields
- duplicate side names (case-insensitive)
- resolving an unknown case
- resolving an already-resolved case
- reading a verdict before resolution
- LLM electing a non-existent side → coerced to `TIE`
- unreadable jury payload → `UserError`

---

## Tests

```bash
pip install genlayer-test
gltest tests/
```

`tests/test_subjective_vote_resolver.py` mocks the LLM (`sim_installMocks`) and
covers the happy path, tie handling, hallucinated-winner coercion, and every
validation edge case above.

---

## Deploy (GenLayer Studio)

1. Run the ASCII scan (file must be pure ASCII — a single `—` breaks schema load):
   ```bash
   python3 -c 'import sys
   for i,l in enumerate(open(sys.argv[1],encoding="utf-8"),1):
       bad=[c for c in l if ord(c)>127]
       if bad: print(f"Line {i}: {bad!r}  {l.strip()}")' contracts/subjective_vote_resolver.py
   ```
   No output = clean.
2. Open <https://studio.genlayer.com/run-debug>.
3. Settings → Reset Storage → Confirm → hard refresh.
4. Deploy `contracts/subjective_vote_resolver.py`.
5. `open_case`, then `resolve`, and confirm each transaction shows
   **`Result: SUCCESS`** (not merely `FINALIZED`).
6. Optionally repeat on the Bradbury testnet and compare rulings.

---

## License

MIT
