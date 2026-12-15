# Offline invariant tests for WarrantyClaimJudge. Pure python3, no genlayer,
# no chain, no key. This mirrors the contract state machine, date math,
# serial guard, and verdict parsing so the rules can be checked anywhere.
# Run: python3 tests/test_invariants.py

VERDICTS = ("APPROVED", "REJECTED", "NEEDS_EVIDENCE")
_MONTH_DAYS = (31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31)


def _is_leap(year):
    return year % 4 == 0 and (year % 100 != 0 or year % 400 == 0)


def parse_date(text):
    parts = text.strip().split("-")
    assert len(parts) == 3 and len(parts[0]) == 4 and len(parts[1]) == 2 and len(parts[2]) == 2
    year, month, day = int(parts[0]), int(parts[1]), int(parts[2])
    assert 1970 <= year <= 2100 and 1 <= month <= 12
    limit = _MONTH_DAYS[month - 1] + (1 if month == 2 and _is_leap(year) else 0)
    assert 1 <= day <= limit
    return year, month, day


def add_months(year, month, day, months):
    total = (year * 12 + (month - 1)) + months
    new_year, new_month = total // 12, total % 12 + 1
    limit = _MONTH_DAYS[new_month - 1] + (1 if new_month == 2 and _is_leap(new_year) else 0)
    return new_year, new_month, min(day, limit)


def normalize_serial(serial):
    cleaned = serial.strip().upper().replace(" ", "").replace("-", "")
    assert 4 <= len(cleaned) <= 64 and cleaned.isalnum()
    return cleaned


def parse_verdict(raw):
    text = str(raw).strip()
    verdict = text.split("|")[0].strip().upper() if text else ""
    return verdict if verdict in VERDICTS else "NEEDS_EVIDENCE"


class Mirror:
    """Pure-python mirror of the contract state machine."""

    def __init__(self, owner="0xowner"):
        self.owner = owner
        self.claims = {}
        self.serial_index = {}

    def submit(self, claim_id, claimant, serial, purchase_date, warranty_months,
               claim_date, defect="x" * 30, policy="y" * 100):
        assert claim_id not in self.claims, "claim exists"
        assert 1 <= warranty_months <= 120
        assert 20 <= len(defect.strip()) <= 1000
        assert 80 <= len(policy.strip()) <= 4000
        purchase = parse_date(purchase_date)
        claimed = parse_date(claim_date)
        assert claimed >= purchase, "claim date before purchase date"
        expiry = add_months(*purchase, warranty_months)
        key = normalize_serial(serial)
        previous_id = self.serial_index.get(key)
        if previous_id is not None:
            previous = self.claims[previous_id]
            assert previous["state"] == "FINAL", "serial already has an active claim"
            assert previous["final_verdict"] != "APPROVED", "serial already remedied"
        self.claims[claim_id] = {
            "state": "SUBMITTED", "claimant": claimant, "serial_key": key,
            "expiry": expiry, "in_warranty": claimed <= expiry,
            "verdict": None, "appeal": None, "final_verdict": None,
            "history": ["SUBMITTED"],
        }
        self.serial_index[key] = claim_id
        return claim_id

    def judge(self, claim_id, raw_verdict):
        claim = self.claims[claim_id]
        assert claim["state"] == "SUBMITTED", "claim not awaiting judgment"
        claim["verdict"] = parse_verdict(raw_verdict)
        claim["state"] = "DECIDED"
        claim["history"].append("DECIDED:" + claim["verdict"])
        return claim["verdict"]

    def appeal(self, claim_id, sender, evidence="z" * 40):
        claim = self.claims[claim_id]
        assert claim["state"] == "DECIDED", "only a decided claim can be appealed"
        assert claim["appeal"] is None, "appeal already used"
        assert sender == claim["claimant"], "claimant only"
        assert 20 <= len(evidence.strip()) <= 1500
        claim["appeal"] = {"evidence": evidence, "previous_verdict": claim["verdict"]}
        claim["state"] = "APPEALED"
        claim["history"].append("APPEALED")
        return claim["state"]

    def judge_appeal(self, claim_id, raw_verdict):
        claim = self.claims[claim_id]
        assert claim["state"] == "APPEALED", "claim not in appeal"
        claim["final_verdict"] = parse_verdict(raw_verdict)
        claim["state"] = "FINAL"
        claim["history"].append("FINAL:" + claim["final_verdict"])
        return claim["final_verdict"]

    def finalize(self, claim_id, sender):
        claim = self.claims[claim_id]
        assert claim["state"] == "DECIDED", "only a decided claim can finalize"
        assert sender in (claim["claimant"], self.owner), "claimant or owner only"
        claim["final_verdict"] = claim["verdict"]
        claim["state"] = "FINAL"
        claim["history"].append("FINAL:" + claim["final_verdict"])
        return claim["final_verdict"]

    def stats(self):
        by_state = {"SUBMITTED": 0, "DECIDED": 0, "APPEALED": 0, "FINAL": 0}
        by_final = {"APPROVED": 0, "REJECTED": 0, "NEEDS_EVIDENCE": 0}
        appeals = 0
        for claim in self.claims.values():
            by_state[claim["state"]] += 1
            if claim["final_verdict"] in by_final:
                by_final[claim["final_verdict"]] += 1
            if claim["appeal"] is not None:
                appeals += 1
        return {"total_claims": len(self.claims), "by_state": by_state,
                "by_final_verdict": by_final, "appeals": appeals}


def expect_failure(fn, label):
    try:
        fn()
    except AssertionError:
        return
    raise AssertionError("expected failure: " + label)


def test_date_math():
    assert add_months(2025, 1, 15, 12) == (2026, 1, 15)
    assert add_months(2025, 1, 31, 1) == (2025, 2, 28)    # clamp, common year
    assert add_months(2024, 1, 31, 1) == (2024, 2, 29)    # clamp, leap year
    assert add_months(2024, 2, 29, 12) == (2025, 2, 28)   # leap day plus a year
    assert add_months(2025, 12, 1, 2) == (2026, 2, 1)     # year rollover
    expect_failure(lambda: parse_date("2025-02-29"), "not a leap year")
    expect_failure(lambda: parse_date("15/01/2025"), "wrong format")
    expect_failure(lambda: parse_date("2025-13-01"), "month 13")


def test_in_warranty_flag():
    m = Mirror()
    m.submit("c1", "0xalice", "SN-1001", "2025-01-15", 12, "2026-01-15")
    assert m.claims["c1"]["in_warranty"] is True           # expiry day counts
    m.submit("c2", "0xalice", "SN-1002", "2025-01-15", 12, "2026-01-16")
    assert m.claims["c2"]["in_warranty"] is False          # one day late
    expect_failure(
        lambda: m.submit("c3", "0xalice", "SN-1003", "2025-06-01", 12, "2025-05-01"),
        "claim before purchase")


def test_happy_path_and_finalize():
    m = Mirror()
    m.submit("c1", "0xalice", "SN-2001", "2025-03-01", 24, "2025-09-01")
    assert m.judge("c1", 'APPROVED | inside warranty, factory defect | Policy: "defects in materials"') == "APPROVED"
    assert m.finalize("c1", "0xalice") == "APPROVED"
    assert m.claims["c1"]["history"] == ["SUBMITTED", "DECIDED:APPROVED", "FINAL:APPROVED"]
    expect_failure(lambda: m.judge("c1", "APPROVED | x | Policy: \"y\""), "judge after final")
    expect_failure(lambda: m.appeal("c1", "0xalice"), "appeal after final")


def test_appeal_once_only():
    m = Mirror()
    m.submit("c1", "0xalice", "SN-3001", "2025-03-01", 12, "2025-09-01")
    expect_failure(lambda: m.appeal("c1", "0xalice"), "appeal before decision")
    m.judge("c1", 'NEEDS_EVIDENCE | cause unclear | Policy: "proof of defect"')
    expect_failure(lambda: m.appeal("c1", "0xbob"), "appeal by stranger")
    assert m.appeal("c1", "0xalice") == "APPEALED"
    expect_failure(lambda: m.appeal("c1", "0xalice"), "second appeal")
    expect_failure(lambda: m.finalize("c1", "0xalice"), "finalize during appeal")
    assert m.judge_appeal("c1", 'APPROVED | service report confirms defect | Policy: "defects"') == "APPROVED"
    assert m.claims["c1"]["state"] == "FINAL"
    expect_failure(lambda: m.judge_appeal("c1", "REJECTED | x | Policy: \"y\""), "re-judge appeal")


def test_duplicate_serial_guard():
    m = Mirror()
    m.submit("c1", "0xalice", "ab-123 cd", "2025-03-01", 12, "2025-09-01")
    # Same unit, different formatting and different claimant: still blocked.
    expect_failure(
        lambda: m.submit("c2", "0xbob", "AB123CD", "2025-03-01", 12, "2025-09-02"),
        "duplicate serial while active")
    m.judge("c1", 'APPROVED | covered | Policy: "defects"')
    m.finalize("c1", "0xalice")
    expect_failure(
        lambda: m.submit("c2", "0xbob", "AB123CD", "2025-03-01", 12, "2025-10-01"),
        "duplicate serial after approved remedy")
    # A finally rejected claim does not lock the serial forever: a genuinely
    # new defect later may be claimed again.
    m.submit("c3", "0xalice", "SN-4001", "2025-03-01", 12, "2025-09-01")
    m.judge("c3", 'REJECTED | accidental damage excluded | Policy: "accidental damage"')
    m.finalize("c3", "0xowner")
    m.submit("c4", "0xalice", "SN4001", "2025-03-01", 12, "2025-11-01")
    assert m.claims["c4"]["state"] == "SUBMITTED"


def test_verdict_parsing_safe_default():
    assert parse_verdict('APPROVED | ok | Policy: "x"') == "APPROVED"
    assert parse_verdict(' rejected | late | Policy: "x"') == "REJECTED"
    assert parse_verdict("Sure, approved!") == "NEEDS_EVIDENCE"
    assert parse_verdict("") == "NEEDS_EVIDENCE"
    assert parse_verdict("APPROVEDDDDD | ok") == "NEEDS_EVIDENCE"


def test_input_bounds():
    m = Mirror()
    expect_failure(lambda: m.submit("c1", "0xa", "SN-1", "2025-01-01", 0, "2025-02-01"),
                   "zero warranty months")
    expect_failure(lambda: m.submit("c1", "0xa", "SN-1", "2025-01-01", 12, "2025-02-01",
                                    defect="short"), "defect too short")
    expect_failure(lambda: m.submit("c1", "0xa", "SN-1", "2025-01-01", 12, "2025-02-01",
                                    policy="too short"), "policy too short")
    expect_failure(lambda: m.submit("c1", "0xa", "!!", "2025-01-01", 12, "2025-02-01"),
                   "serial not alphanumeric")


def test_stats():
    m = Mirror()
    m.submit("c1", "0xalice", "SN-5001", "2025-01-01", 12, "2025-06-01")
    m.submit("c2", "0xbob", "SN-5002", "2025-01-01", 12, "2025-06-01")
    m.submit("c3", "0xcarol", "SN-5003", "2025-01-01", 12, "2025-06-01")
    m.judge("c1", 'APPROVED | covered | Policy: "defects"')
    m.finalize("c1", "0xalice")
    m.judge("c2", 'REJECTED | excluded | Policy: "accidental"')
    m.appeal("c2", "0xbob")
    stats = m.stats()
    assert stats["total_claims"] == 3
    assert stats["by_state"] == {"SUBMITTED": 1, "DECIDED": 0, "APPEALED": 1, "FINAL": 1}
    assert stats["by_final_verdict"] == {"APPROVED": 1, "REJECTED": 0, "NEEDS_EVIDENCE": 0}
    assert stats["appeals"] == 1


if __name__ == "__main__":
    test_date_math()
    test_in_warranty_flag()
    test_happy_path_and_finalize()
    test_appeal_once_only()
    test_duplicate_serial_guard()
    test_verdict_parsing_safe_default()
    test_input_bounds()
    test_stats()
    print("all invariant tests passed (8 test groups)")
