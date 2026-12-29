import json
import sys
import types
import importlib.util
from pathlib import Path


def _install_genlayer_stub():
    gl_mod = types.ModuleType("genlayer")

    class _FakeAddress:
        def __init__(self, val):
            s = str(val).strip()
            if not s.startswith("0x") or len(s) != 42:
                raise ValueError(f"Invalid address: {val}")
            self._norm = "0x" + s[2:].lower()

        def __str__(self):
            return self._norm

        def __eq__(self, other):
            if isinstance(other, _FakeAddress):
                return self._norm == other._norm
            return False

        def __hash__(self):
            return hash(self._norm)

    class _FakeResp:
        def __init__(self, status, body_str):
            self.status = status
            self.body = body_str.encode("utf-8")

    state = {
        "sender": _FakeAddress("0x" + "1" * 40),
        "value": 0,
        "datetime": "2026-12-29T10:00:00Z",
        "web_map": {},
        "contracts": {},
        "transfers": [],
    }

    class _FakeWeb:
        @staticmethod
        def get(url):
            resp = state["web_map"].get(url)
            if resp is None:
                return _FakeResp(404, "{}")
            return _FakeResp(resp[0], resp[1])

    class _FakeNondet:
        web = _FakeWeb()

    class _FakeEq:
        @staticmethod
        def strict_eq(fn):
            return fn()

    class _FakeMsg:
        pass

    def _get_contract_at(addr):
        target = state["contracts"][str(addr)]
        class _Wrapper:
            def view(self):
                return target
        return _Wrapper()

    class _WalletStub:
        def __init__(self, addr):
            self.addr = addr
        def emit_transfer(self, value, on="finalized"):
            state["transfers"].append((str(self.addr), int(value), on))

    gl_mod.Address = _FakeAddress
    gl_mod.u256 = int
    gl_mod.TreeMap = dict
    gl_mod.DynArray = list
    gl_mod.Contract = object
    gl_mod.nondet = _FakeNondet()
    gl_mod.eq_principle = _FakeEq()
    gl_mod.message = _FakeMsg()
    gl_mod.message_raw = {"datetime": state["datetime"]}
    gl_mod.get_contract_at = _get_contract_at

    def _no_op(*a, **kw):
        def _wrap(obj):
            return obj
        return _wrap

    class _Pub:
        @staticmethod
        def view(fn):
            return fn
        class _Write:
            def __call__(self, fn):
                return fn
            @staticmethod
            def payable(fn):
                return fn
        write = _Write()

    class _Evm:
        @staticmethod
        def contract_interface(cls):
            return _WalletStub

    gl_mod.public = _Pub()
    gl_mod.evm = _Evm()
    gl_mod.gl = gl_mod

    sys.modules["genlayer"] = gl_mod
    return gl_mod, state


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _set_ctx(gl_mod, state, sender, value=0, dt=None):
    a = gl_mod.Address(sender)
    state["sender"] = a
    gl_mod.message.sender_address = a
    gl_mod.message.value = value
    if dt is not None:
        gl_mod.message_raw["datetime"] = dt


def _make_pair(gl_mod, state):
    root = Path(__file__).resolve().parent.parent / "contracts"
    om = _load("clinical_trial_oracle", root / "clinical_trial_oracle.py")
    vm = _load("trial_escrow_vault", root / "trial_escrow_vault.py")
    oracle = om.ClinicalTrialOracle()
    oracle.milestone_ids = []
    oracle.milestones = {}
    oracle_addr = "0x" + "a" * 40
    state["contracts"][oracle_addr] = oracle
    vault = vm.TrialEscrowVault(oracle_addr)
    vault.grant_ids = []
    vault.grants = {}
    vault.pledges = {}
    vault.refund_claimed = {}
    vault.withdrawable = {}
    return oracle, vault


def test_1_retro_verified_payout_and_withdraw():
    gl_mod, state = _install_genlayer_stub()
    _set_ctx(gl_mod, state, "0x" + "1" * 40, dt="2026-12-29T10:00:00Z")
    oracle, vault = _make_pair(gl_mod, state)

    ct_url = "https://clinicaltrials.gov/api/v2/studies/NCT04368728?fields=NCTId,BriefTitle,OverallStatus,HasResults,PrimaryCompletionDate,ResultsFirstPostDate,ReferencePMID,ReferenceType"
    pm_url = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi?db=pubmed&id=33301246&retmode=json"
    state["web_map"][ct_url] = (200, json.dumps({
        "protocolSection": {
            "identificationModule": {"nctId": "NCT04368728", "briefTitle": "BNT162b2 Vaccine Study"},
            "statusModule": {"overallStatus": "COMPLETED", "primaryCompletionDateStruct": {"date": "2023-02-10"}, "resultsFirstPostDateStruct": {"date": "2026-03-25"}},
            "referencesModule": {"references": [{"pmid": "33301246", "type": "DERIVED"}]},
        },
        "hasResults": True,
    }))
    state["web_map"][pm_url] = (200, json.dumps({
        "result": {"33301246": {"uid": "33301246", "title": "Safety and Efficacy", "source": "N Engl J Med", "pubdate": "2020 Dec 31", "articleids": [{"idtype": "doi", "value": "10.1056/NEJMoa2034577"}]}}
    }))

    mid = oracle.register_trial_milestone("NCT04368728", "RETRO_VERIFICATION", "2027-01-01T00:00:00Z", True, "33301246", "COVID Vaccine Trial")
    ben1 = "0x" + "2" * 40
    gid = vault.create_grant(mid, ben1, 6000)
    _set_ctx(gl_mod, state, "0x" + "3" * 40, value=600)
    vault.pledge_grant(gid)
    _set_ctx(gl_mod, state, "0x" + "4" * 40, value=400)
    vault.pledge_grant(gid)

    st = oracle.verify_milestone(mid)
    assert st == "VERIFIED_OPEN_RESULTS", st
    assert vault.settle_grant(gid) == "PAID_FULL"
    _set_ctx(gl_mod, state, ben1)
    assert vault.withdraw() == "WITHDRAWN:1000"
    assert vault.get_accounting_invariant()["invariant_balanced"] is True
    print("PASS: test_1_retro_verified_payout_and_withdraw")


def test_2_prospective_baseline_anti_cheat():
    gl_mod, state = _install_genlayer_stub()
    _set_ctx(gl_mod, state, "0x" + "1" * 40, dt="2026-12-29T10:00:00Z")
    oracle, vault = _make_pair(gl_mod, state)

    ct_url = "https://clinicaltrials.gov/api/v2/studies/NCT04368728?fields=NCTId,BriefTitle,OverallStatus,HasResults,PrimaryCompletionDate,ResultsFirstPostDate,ReferencePMID,ReferenceType"
    state["web_map"][ct_url] = (200, json.dumps({
        "protocolSection": {
            "identificationModule": {"nctId": "NCT04368728", "briefTitle": "Already Published"},
            "statusModule": {"overallStatus": "COMPLETED"},
        },
        "hasResults": True,
    }))
    mid = oracle.register_trial_milestone("NCT04368728", "PROSPECTIVE_BOUNTY", "2027-06-01T00:00:00Z", False, "", "Cheat Attempt")
    assert oracle.capture_baseline(mid) == "ALREADY_PUBLISHED_AT_BASELINE"
    try:
        vault.create_grant(mid, "0x" + "2" * 40, 10000)
        raise AssertionError("Should reject grant on ALREADY_PUBLISHED_AT_BASELINE")
    except ValueError:
        pass
    print("PASS: test_2_prospective_baseline_anti_cheat")


def test_3_prospective_deadline_miss_full_refunds():
    gl_mod, state = _install_genlayer_stub()
    _set_ctx(gl_mod, state, "0x" + "1" * 40, dt="2026-12-29T10:00:00Z")
    oracle, vault = _make_pair(gl_mod, state)

    ct_url = "https://clinicaltrials.gov/api/v2/studies/NCT07769606?fields=NCTId,BriefTitle,OverallStatus,HasResults,PrimaryCompletionDate,ResultsFirstPostDate,ReferencePMID,ReferenceType"
    state["web_map"][ct_url] = (200, json.dumps({
        "protocolSection": {
            "identificationModule": {"nctId": "NCT07769606", "briefTitle": "Urine Research Biobank"},
            "statusModule": {"overallStatus": "RECRUITING"},
        },
        "hasResults": False,
    }))
    mid = oracle.register_trial_milestone("NCT07769606", "PROSPECTIVE_BOUNTY", "2027-01-10T00:00:00Z", False, "", "Biobank Bounty")
    assert oracle.capture_baseline(mid) == "BASELINE_ACTIVE"
    gid = vault.create_grant(mid, "0x" + "2" * 40, 10000)

    f1, f2 = "0x" + "3" * 40, "0x" + "4" * 40
    _set_ctx(gl_mod, state, f1, value=700, dt="2026-12-30T00:00:00Z")
    vault.pledge_grant(gid)
    _set_ctx(gl_mod, state, f2, value=300, dt="2026-12-30T00:00:00Z")
    vault.pledge_grant(gid)

    # Before deadline -> stays BASELINE_ACTIVE
    assert oracle.verify_milestone(mid) == "BASELINE_ACTIVE"
    # After deadline -> DEADLINE_MISSED
    _set_ctx(gl_mod, state, f1, dt="2027-01-11T00:00:00Z")
    assert oracle.verify_milestone(mid) == "DEADLINE_MISSED"
    assert vault.settle_grant(gid) == "REFUNDABLE:DEADLINE_MISSED"
    assert vault.claim_refund(gid) == "REFUNDED:700"
    assert vault.withdraw() == "WITHDRAWN:700"
    _set_ctx(gl_mod, state, f2, dt="2027-01-11T00:00:00Z")
    assert vault.claim_refund(gid) == "REFUNDED:300"
    assert vault.withdraw() == "WITHDRAWN:300"
    assert vault.get_accounting_invariant()["invariant_balanced"] is True
    assert vault.get_accounting_invariant()["total_active_locked_wei"] == "0"
    print("PASS: test_3_prospective_deadline_miss_full_refunds")


def test_4_pubmed_fault_fails_closed_oracle_unavailable():
    gl_mod, state = _install_genlayer_stub()
    _set_ctx(gl_mod, state, "0x" + "1" * 40, dt="2026-12-29T10:00:00Z")
    oracle, vault = _make_pair(gl_mod, state)

    ct_url = "https://clinicaltrials.gov/api/v2/studies/NCT04368728?fields=NCTId,BriefTitle,OverallStatus,HasResults,PrimaryCompletionDate,ResultsFirstPostDate,ReferencePMID,ReferenceType"
    pm_url = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi?db=pubmed&id=33301246&retmode=json"
    state["web_map"][ct_url] = (200, json.dumps({
        "protocolSection": {
            "identificationModule": {"nctId": "NCT04368728", "briefTitle": "Study"},
            "statusModule": {"overallStatus": "COMPLETED"},
            "referencesModule": {"references": [{"pmid": "33301246", "type": "RESULTS"}]},
        },
        "hasResults": True,
    }))
    state["web_map"][pm_url] = (503, "Service Unavailable")

    mid = oracle.register_trial_milestone("NCT04368728", "RETRO_VERIFICATION", "2027-01-01T00:00:00Z", True, "33301246", "PM Fault")
    gid = vault.create_grant(mid, "0x" + "2" * 40, 6000)
    _set_ctx(gl_mod, state, "0x" + "3" * 40, value=500)
    vault.pledge_grant(gid)

    assert oracle.verify_milestone(mid) == "ORACLE_UNAVAILABLE"
    assert vault.settle_grant(gid) == "REFUNDABLE:ORACLE_UNAVAILABLE"
    assert vault.claim_refund(gid) == "REFUNDED:500"
    assert vault.withdraw() == "WITHDRAWN:500"
    assert vault.get_accounting_invariant()["invariant_balanced"] is True
    print("PASS: test_4_pubmed_fault_fails_closed_oracle_unavailable")


def test_5_mixed_case_hex_transfer_beneficiary():
    gl_mod, state = _install_genlayer_stub()
    _set_ctx(gl_mod, state, "0x" + "1" * 40, dt="2026-12-29T10:00:00Z")
    oracle, vault = _make_pair(gl_mod, state)

    ct_url = "https://clinicaltrials.gov/api/v2/studies/NCT04368728?fields=NCTId,BriefTitle,OverallStatus,HasResults,PrimaryCompletionDate,ResultsFirstPostDate,ReferencePMID,ReferenceType"
    state["web_map"][ct_url] = (200, json.dumps({
        "protocolSection": {
            "identificationModule": {"nctId": "NCT04368728", "briefTitle": "Study"},
            "statusModule": {"overallStatus": "COMPLETED"},
        },
        "hasResults": True,
    }))
    mid = oracle.register_trial_milestone("NCT04368728", "RETRO_VERIFICATION", "2027-01-01T00:00:00Z", False, "", "Hex Case")
    b1_mixed = "0xAbCdEf1234567890aBcDeF1234567890AbCdEf12"
    b2_mixed = "0xDeAdBeEf00000000000000000000000000000001"
    b3_mixed = "0x000000000000000000000000000000000000bEEF"
    gid = vault.create_grant(mid, b1_mixed, 10000)

    # First holder transfers using lowercase sender representation
    _set_ctx(gl_mod, state, b1_mixed.lower())
    vault.transfer_beneficiary(gid, b2_mixed)
    # Second holder transfers using uppercase sender representation
    _set_ctx(gl_mod, state, "0x" + b2_mixed[2:].upper())
    vault.transfer_beneficiary(gid, b3_mixed)
    assert vault.get_grant(gid)["beneficiary"] == b3_mixed.lower()
    print("PASS: test_5_mixed_case_hex_transfer_beneficiary")


if __name__ == "__main__":
    test_1_retro_verified_payout_and_withdraw()
    test_2_prospective_baseline_anti_cheat()
    test_3_prospective_deadline_miss_full_refunds()
    test_4_pubmed_fault_fails_closed_oracle_unavailable()
    test_5_mixed_case_hex_transfer_beneficiary()
    print("ALL 5/5 TRIALOPENFUND TESTS PASSED!")
