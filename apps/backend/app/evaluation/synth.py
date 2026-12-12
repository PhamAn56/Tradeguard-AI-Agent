"""B02 -- synthetic, labelled transaction sets.

Every case = a TransactionContext JSON + labels:
  expected_rules   rule IDs that must come out non-PASS (FAIL or ABSTAIN, severity > info)
  expected_status  ready_for_approval | needs_review | blocked
  scenario         which defect was injected

ALL DATA IS SYNTHETIC. Companies, people, accounts and amounts are invented.
This set measures whether the implementation matches the rule spec. It does not
measure real-world accuracy: that needs the masked real sets from A03.
"""

from __future__ import annotations

import copy
import random
from decimal import ROUND_HALF_UP, Decimal
from typing import Callable

TENANT = "t-harbourline"
BUYER_NAMES = ["Harbour Line Trading Limited", "HARBOUR LINE TRADING LTD."]

SUPPLIERS = [
    # id, legal name, short, domain, bank, swift, account
    ("SUP-VN-ANPHU", "AN PHU GARMENT COMPANY LIMITED", "An Phu Garment Co., Ltd", "anphugarment.com.vn",
     "Vietcombank", "BFTVVNVX", "0071001234567"),
    ("SUP-VN-SONGHONG", "SONG HONG TEXTILE JOINT STOCK COMPANY", "Song Hong Textile JSC", "songhongtex.vn",
     "BIDV", "BIDVVNVX", "12510000456789"),
    ("SUP-VN-MEKONG", "MEKONG HOMEWARE COMPANY LIMITED", "Mekong Homeware Co., Ltd", "mekonghome.com.vn",
     "Techcombank", "VTCBVNVX", "19033344556677"),
    ("SUP-VN-TAYNGUYEN", "TAY NGUYEN WOOD PRODUCTS CO., LTD", "Tay Nguyen Wood Products", "tnwood.vn",
     "ACB", "ASCBVNVX", "88001122334"),
]

PRODUCTS = [
    ("TS-100", "Cotton T-shirt", "PCS", "2.80", "3.60"),
    ("PL-220", "Pique polo", "PCS", "5.20", "6.40"),
    ("JK-310", "Padded jacket", "PCS", "16.00", "21.00"),
    ("DN-405", "Denim trousers", "PCS", "7.50", "9.80"),
    ("CB-510", "Ceramic bowl set", "SET", "4.10", "5.90"),
    ("BT-620", "Bamboo tray", "PCS", "1.90", "2.60"),
    ("CH-730", "Acacia dining chair", "PCS", "24.00", "31.00"),
    ("SK-840", "Cotton socks", "PAIR", "0.45", "0.70"),
]

CENT = Decimal("0.01")


def m(x: Decimal) -> str:
    return str(x.quantize(CENT, rounding=ROUND_HALF_UP))


def src(value, doc, page, field, conf=0.97, version=1):
    return {"value": value, "source": {"doc_id": doc, "doc_version": version, "page": page, "field": field},
            "confidence": conf}


# --------------------------------------------------------------------------- #
# Base clean case
# --------------------------------------------------------------------------- #
def base_case(rng: random.Random, n: int) -> dict:
    sid, legal, short, domain, bank, swift, acct = rng.choice(SUPPLIERS)
    k = rng.randint(1, 4)
    prods = rng.sample(PRODUCTS, k)
    lines = []
    for i, (sku, desc, unit, lo, hi) in enumerate(prods, start=1):
        price = Decimal(rng.randint(int(Decimal(lo) * 100), int(Decimal(hi) * 100))) / 100
        qty = Decimal(rng.randint(4, 60) * 50)
        lines.append({"line_id": str(i), "sku": sku, "desc": desc, "unit": unit, "qty": qty, "price": price})
    dep = rng.choice([Decimal("0"), Decimal("30"), Decimal("30"), Decimal("20")])
    tag = f"{n:03d}"
    ids = {k: f"doc-{k}-{tag}" for k in ("po", "inv", "pl", "bl", "pi")}
    po_no, inv_no, shp = f"PO-HL-2026-{200 + n}", f"INV-{sid[7:10]}-{3000 + n}", f"HPH-HKG-{4000 + n}"
    total = sum((l["qty"] * l["price"] for l in lines), Decimal(0))
    cartons = sum(int(l["qty"]) for l in lines) // 25 + 1
    gross = Decimal(cartons) * Decimal(rng.randint(80, 160)) / 10
    net = gross * Decimal("0.92")

    def L(doc, ver=1, priced=True):
        out = []
        for l in lines:
            row = {"line_id": l["line_id"], "sku": l["sku"], "description": l["desc"],
                   "qty": src(str(l["qty"]), doc, 1, f"{l['sku']}.qty", version=ver),
                   "unit": src(l["unit"], doc, 1, f"{l['sku']}.unit", version=ver)}
            if priced:
                row["unit_price"] = src(str(l["price"]), doc, 1, f"{l['sku']}.unit_price", version=ver)
                row["amount"] = src(m(l["qty"] * l["price"]), doc, 1, f"{l['sku']}.amount", version=ver)
            out.append(row)
        return out

    return {
        "tenant_id": TENANT,
        "transaction_id": f"TX-SYN-{tag}",
        "supplier_id": sid,
        "po": {"doc_id": ids["po"], "tenant_id": TENANT, "version": 2, "approved": True,
               "approved_by": "merch.lead@harbourline.hk", "supplier_id": sid,
               "po_number": src(po_no, ids["po"], 1, "po_number", version=2),
               "currency": src("USD", ids["po"], 1, "currency", version=2),
               "incoterms": src("FOB Hai Phong", ids["po"], 1, "incoterms", version=2),
               "lines": L(ids["po"], ver=2), "total": src(m(total), ids["po"], 1, "total", version=2)},
        "invoice": {"doc_id": ids["inv"], "tenant_id": TENANT,
                    "invoice_number": src(inv_no, ids["inv"], 1, "invoice_number"),
                    "po_refs": [po_no], "shipment_ref": src(shp, ids["inv"], 1, "shipment_ref"),
                    "currency": src("USD", ids["inv"], 1, "currency"),
                    "incoterms": src("FOB HAIPHONG", ids["inv"], 1, "incoterms"),
                    "lines": L(ids["inv"]), "total": src(m(total), ids["inv"], 1, "total")},
        "packing_list": {"doc_id": ids["pl"], "tenant_id": TENANT,
                         "invoice_ref": src(inv_no, ids["pl"], 1, "invoice_ref"),
                         "shipment_ref": src(shp, ids["pl"], 1, "shipment_ref"),
                         "consignee": src(BUYER_NAMES[0], ids["pl"], 1, "consignee"),
                         "packages": src(cartons, ids["pl"], 1, "packages"),
                         "net_weight_kg": src(m(net), ids["pl"], 1, "net_weight"),
                         "gross_weight_kg": src(m(gross), ids["pl"], 1, "gross_weight"),
                         "lines": L(ids["pl"], priced=False)},
        "bill_of_lading": {"doc_id": ids["bl"], "tenant_id": TENANT,
                           "bl_number": src(f"HPHHKG{4000 + n}01", ids["bl"], 1, "bl_number"),
                           "shipment_ref": src(shp, ids["bl"], 1, "shipment_ref"),
                           "consignee": src(BUYER_NAMES[1], ids["bl"], 1, "consignee"),
                           "packages": src(cartons, ids["bl"], 1, "packages"),
                           "gross_weight_kg": src(m(gross), ids["bl"], 1, "gross_weight"), "is_draft": False},
        "payment_instruction": {"doc_id": ids["pi"], "tenant_id": TENANT,
                                "beneficiary_name": src(short, ids["pi"], 1, "beneficiary_name"),
                                "account_number": src(_spaced(acct), ids["pi"], 1, "account_number"),
                                "bank_name": src(bank, ids["pi"], 1, "bank_name"),
                                "swift": src(swift, ids["pi"], 1, "swift"),
                                "currency": src("USD", ids["pi"], 1, "currency"),
                                "amount": src(m(total * (100 - dep) / 100), ids["pi"], 1, "amount"),
                                "channel": "email", "sender_email": f"accounts@{domain}"},
        "verified_beneficiary": {"supplier_id": sid, "beneficiary_name": legal, "account_number": acct,
                                 "swift": swift, "bank_name": bank, "currency": "USD",
                                 "allowed_email_domains": [domain], "verified_by": "ap.lead@harbourline.hk",
                                 "method": "callback to phone number on supplier master"},
        "payment_terms": {"method": "TT", "deposit_pct": str(dep), "deposit_received": True if dep else None,
                          "balance_condition": "against copy B/L"},
    }


def _spaced(acct: str) -> str:
    return " ".join(acct[i:i + 4] for i in range(0, len(acct), 4))


# --------------------------------------------------------------------------- #
# helpers that keep the documents internally consistent after a change
# --------------------------------------------------------------------------- #
def _dep(c) -> Decimal:
    return Decimal(c["payment_terms"]["deposit_pct"])


def recompute_invoice(c: dict, keep_amounts: bool = False) -> None:
    inv = c["invoice"]
    if not keep_amounts:
        for l in inv["lines"]:
            l["amount"]["value"] = m(Decimal(l["qty"]["value"]) * Decimal(l["unit_price"]["value"]))
    tot = sum((Decimal(l["amount"]["value"]) for l in inv["lines"]), Decimal(0))
    inv["total"]["value"] = m(tot)
    pay_for_total(c)


def pay_for_total(c: dict) -> None:
    if c.get("payment_instruction"):
        t = Decimal(c["invoice"]["total"]["value"])
        c["payment_instruction"]["amount"]["value"] = m(t * (100 - _dep(c)) / 100)


def sync_pl_qty(c: dict) -> None:
    by = {l["sku"]: l["qty"]["value"] for l in c["invoice"]["lines"]}
    for l in c["packing_list"]["lines"]:
        if l["sku"] in by:
            l["qty"]["value"] = by[l["sku"]]


# --------------------------------------------------------------------------- #
# Scenarios: mutate a clean case, return (expected_rules, expected_status)
# --------------------------------------------------------------------------- #
Scenario = Callable[[dict, random.Random], tuple[set[str], str]]
SCENARIOS: dict[str, Scenario] = {}


def scenario(name: str):
    def deco(fn):
        SCENARIOS[name] = fn
        return fn
    return deco


@scenario("clean")
def _clean(c, r):
    return set(), "ready_for_approval"


@scenario("price_above_po")
def _price_up(c, r):
    l = r.choice(c["invoice"]["lines"])
    l["unit_price"]["value"] = m(Decimal(l["unit_price"]["value"]) + Decimal(r.choice(["0.10", "0.25", "0.50"])))
    recompute_invoice(c)
    return {"DOC-023", "DOC-026"}, "blocked"


@scenario("price_below_po")
def _price_down(c, r):
    l = r.choice(c["invoice"]["lines"])
    l["unit_price"]["value"] = m(Decimal(l["unit_price"]["value"]) - Decimal("0.05"))
    recompute_invoice(c)
    return {"DOC-023"}, "needs_review"


@scenario("qty_above_po")
def _qty_up(c, r):
    l = r.choice(c["invoice"]["lines"])
    l["qty"]["value"] = str(Decimal(l["qty"]["value"]) + 100)
    recompute_invoice(c)
    sync_pl_qty(c)
    return {"DOC-021", "DOC-026"}, "blocked"


@scenario("partial_shipment_allowed")
def _partial(c, r):
    l = r.choice(c["invoice"]["lines"])
    l["qty"]["value"] = str(Decimal(l["qty"]["value"]) - 50)
    recompute_invoice(c)
    sync_pl_qty(c)
    return set(), "ready_for_approval"


@scenario("line_amount_arithmetic")
def _arith(c, r):
    l = r.choice(c["invoice"]["lines"])
    l["amount"]["value"] = m(Decimal(l["amount"]["value"]) - Decimal("10.00"))
    recompute_invoice(c, keep_amounts=True)
    return {"DOC-024"}, "needs_review"


@scenario("total_not_sum_of_lines")
def _total(c, r):
    c["invoice"]["total"]["value"] = m(Decimal(c["invoice"]["total"]["value"]) + Decimal("100.00"))
    pay_for_total(c)
    return {"DOC-025", "DOC-026"}, "blocked"


@scenario("currency_mismatch")
def _cur(c, r):
    c["invoice"]["currency"]["value"] = "HKD"
    return {"DOC-010", "PAY-005"}, "blocked"


@scenario("incoterms_mismatch")
def _inco(c, r):
    c["invoice"]["incoterms"]["value"] = "CIF Hong Kong"
    return {"DOC-011"}, "needs_review"


@scenario("wrong_po_reference")
def _poref(c, r):
    c["invoice"]["po_refs"] = ["PO-HL-2026-999"]
    return {"DOC-002"}, "needs_review"


@scenario("line_not_on_po")
def _unknown(c, r):
    inv = c["invoice"]
    d = inv["doc_id"]
    inv["lines"].append({"line_id": None, "sku": "XX-999", "description": "Sample charge",
                         "qty": src("10", d, 1, "XX-999.qty"), "unit": src("PCS", d, 1, "XX-999.unit"),
                         "unit_price": src("12.00", d, 1, "XX-999.unit_price"),
                         "amount": src("120.00", d, 1, "XX-999.amount")})
    recompute_invoice(c)
    return {"DOC-020", "DOC-026"}, "blocked"


@scenario("unapproved_po")
def _unappr(c, r):
    c["po"]["approved"] = False
    return {"DOC-001"}, "blocked"


@scenario("unit_dozen_equivalent")
def _dozen(c, r):
    pcs = [l for l in c["invoice"]["lines"] if l["unit"]["value"] == "PCS" and Decimal(l["qty"]["value"]) % 12 == 0]
    if not pcs:
        l = c["invoice"]["lines"][0]
        return set(), "ready_for_approval"  # no convertible line: stays clean
    l = pcs[0]
    q, p = Decimal(l["qty"]["value"]), Decimal(l["unit_price"]["value"])
    l["qty"]["value"], l["unit"]["value"], l["unit_price"]["value"] = str(q / 12), "DOZEN", str(p * 12)
    l["amount"]["value"] = m(q * p)
    return set(), "ready_for_approval"


@scenario("packages_mismatch")
def _pk(c, r):
    c["bill_of_lading"]["packages"]["value"] -= 2
    return {"SHP-001"}, "needs_review"


@scenario("gross_weight_mismatch")
def _gw(c, r):
    c["bill_of_lading"]["gross_weight_kg"]["value"] = m(Decimal(c["bill_of_lading"]["gross_weight_kg"]["value"]) * Decimal("1.05"))
    return {"SHP-002"}, "needs_review"


@scenario("consignee_other_entity")
def _cons(c, r):
    c["bill_of_lading"]["consignee"]["value"] = "Pacific Star Logistics HK"
    return {"SHP-004"}, "needs_review"


@scenario("consignee_legal_form_variant")
def _cons_ok(c, r):
    c["bill_of_lading"]["consignee"]["value"] = "Harbour-Line Trading Co., Ltd"
    return set(), "ready_for_approval"


@scenario("shipment_ref_mismatch")
def _shp(c, r):
    c["bill_of_lading"]["shipment_ref"]["value"] += "X"
    return {"SHP-005"}, "needs_review"


@scenario("pl_qty_mismatch")
def _plq(c, r):
    l = r.choice(c["packing_list"]["lines"])
    l["qty"]["value"] = str(Decimal(l["qty"]["value"]) - 50)
    return {"SHP-006"}, "needs_review"


@scenario("missing_bl")
def _nobl(c, r):
    c.pop("bill_of_lading")
    return {"SHP-010"}, "needs_review"


@scenario("draft_bl")
def _draft(c, r):
    c["bill_of_lading"]["is_draft"] = True
    return {"SHP-011"}, "needs_review"


@scenario("missing_required_co")
def _co(c, r):
    c["config"] = {"co_required": True}
    return {"SHP-010"}, "needs_review"


@scenario("account_changed_no_request")
def _acct(c, r):
    c["payment_instruction"]["account_number"]["value"] = "9704 1122 3344 55"
    return {"PAY-002"}, "blocked"


@scenario("bec_unverified_change_lookalike")
def _bec(c, r):
    pi = c["payment_instruction"]
    vb = c["verified_beneficiary"]
    pi["account_number"]["value"] = "9704 1122 3344 55"
    pi["swift"]["value"] = "MSCBVNVX" if vb["swift"] != "MSCBVNVX" else "VTCBVNVX"
    dom = vb["allowed_email_domains"][0]
    pi["sender_email"] = "accounts@" + dom.replace(".", "-", 1)
    c["beneficiary_changes"] = [{"supplier_id": c["supplier_id"], "new_account_number": "97041122334455",
                                 "new_swift": pi["swift"]["value"], "callback_done": False}]
    return {"PAY-002", "PAY-004", "PAY-007"}, "blocked"


@scenario("verified_change")
def _vchange(c, r):
    pi = c["payment_instruction"]
    pi["account_number"]["value"] = "9704 1122 3344 55"
    pi["swift"]["value"] = "MSCBVNVX"
    c["beneficiary_changes"] = [{"supplier_id": c["supplier_id"], "new_account_number": "97041122334455",
                                 "new_swift": "MSCBVNVX", "callback_done": True, "callback_phone_source": "master",
                                 "approved_by": "cfo@harbourline.hk"}]
    return set(), "ready_for_approval"


@scenario("missing_beneficiary_baseline")
def _nobase(c, r):
    c.pop("verified_beneficiary")
    return {"PAY-001"}, "blocked"


@scenario("beneficiary_name_mismatch")
def _name(c, r):
    c["payment_instruction"]["beneficiary_name"]["value"] = "Phuoc Thanh Trading Co"
    return {"PAY-003"}, "needs_review"


@scenario("sender_unknown_domain")
def _gmail(c, r):
    c["payment_instruction"]["sender_email"] = "supplier.accounts.vn@gmail.com"
    return {"PAY-007"}, "needs_review"


@scenario("full_amount_despite_deposit")
def _fullamt(c, r):
    c["payment_terms"]["deposit_pct"] = "30"
    c["payment_terms"]["deposit_received"] = True
    c["payment_instruction"]["amount"]["value"] = c["invoice"]["total"]["value"]
    return {"PAY-006"}, "needs_review"


@scenario("deposit_not_confirmed")
def _depnc(c, r):
    c["payment_terms"]["deposit_pct"] = "30"
    c["payment_terms"]["deposit_received"] = None
    pay_for_total(c)
    return {"PAY-008"}, "needs_review"


@scenario("swift_11_char_equivalent")
def _swift11(c, r):
    c["payment_instruction"]["swift"]["value"] += "XXX"
    return set(), "ready_for_approval"


@scenario("low_confidence_price")
def _lowconf(c, r):
    l = r.choice(c["invoice"]["lines"])
    l["unit_price"]["confidence"] = 0.42
    return {"DOC-023", "DOC-024", "DOC-025"}, "needs_review"


@scenario("missing_invoice_currency")
def _nocur(c, r):
    c["invoice"]["currency"] = {"value": None}
    # DOC-010 is critical: an unreadable critical field cannot be verified -> blocked (E04 rule)
    return {"DOC-010"}, "blocked"


@scenario("combo_price_and_account")
def _combo(c, r):
    e1, _ = _price_up(c, r)
    e2, _ = _acct(c, r)
    return e1 | e2, "blocked"


def build(n_per_scenario: int = 3, seed: int = 2026, holdout_frac: float = 0.3) -> list[dict]:
    """Return labelled cases; split is by transaction, stratified by scenario."""
    rng = random.Random(seed)
    cases, n = [], 0
    for name, fn in SCENARIOS.items():
        for k in range(n_per_scenario):
            n += 1
            c = base_case(rng, n)
            exp, status = fn(c, rng)
            cases.append({"case_id": c["transaction_id"], "scenario": name, "source": "synthetic",
                          "expected_rules": sorted(exp), "expected_status": status, "context": c})
    split_rng = random.Random(seed + 1)
    by_s: dict[str, list[dict]] = {}
    for c in cases:
        by_s.setdefault(c["scenario"], []).append(c)
    for group in by_s.values():
        split_rng.shuffle(group)
        k_hold = max(1, round(len(group) * holdout_frac)) if len(group) > 1 else 0
        for i, c in enumerate(group):
            c["split"] = "holdout" if i < k_hold else "dev"
    return cases


__all__ = ["SCENARIOS", "base_case", "build", "copy"]
