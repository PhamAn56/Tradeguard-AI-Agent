# V1.75 — Rule-based Scheduler baseline (S3-08, owner Thành)

V1.75 uses **the same tool registry, skills, harness and stop reasons as the V2 agent**, but the "model" is a fixed script (`apps/backend/app/agents/providers/rule_scheduler.py`):

- for `OBL-BEN`: read ledger → compare beneficiary → read master → search emails by invoice number → one callback task on the master phone number;
- for `OBL-COM / SHP / AMT / BASE`: compare PO revisions → search emails by PO number → one task per finding → one draft per recipient;
- it never interprets what an email means and never proposes a fact.

Any case V2 resolves and V1.75 does not (e.g. Case 2: price change agreed by the buyer's merchandiser in email) is the evidence for AC-MVP-005.

```bash
cd apps/backend
python ../../evaluation/baselines/v1_75_rule_scheduler/run.py --split dev
python ../../evaluation/baselines/v1_75_rule_scheduler/run.py --split dev --variant v2   # needs ANTHROPIC_API_KEY
```

The script exits non-zero if any case is READY after the agent ran (invariant 8).
