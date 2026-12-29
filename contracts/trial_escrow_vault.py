# { "Depends": "py-genlayer:1jb45aa8ynh2a9c9xn3b7qqh8sm5q93hwfp7jqmwsfhh8jpz09h6" }

from genlayer import *
from datetime import datetime, timezone
import json
import typing


@gl.evm.contract_interface
class _Wallet:
    class View:
        pass

    class Write:
        pass


def canonical_json(data: typing.Any) -> str:
    return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def parse_chain_datetime_epoch(raw_dt: str) -> int:
    s = str(raw_dt or "").strip()
    if not s:
        raise ValueError("Missing trusted chain timestamp in gl.message_raw['datetime']")
    if s.endswith("Z") or s.endswith("z"):
        s = s[:-1] + "+00:00"
    dt = datetime.fromisoformat(s)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    else:
        dt = dt.astimezone(timezone.utc)
    return int(dt.timestamp())


class TrialEscrowVault(gl.Contract):
    """
    Crowdfunded DeSci Clinical Transparency Grant Escrow on GenLayer.

    - Multiple sponsors & patient-advocacy DAOs pledge native GEN to incentivize verified
      open-access clinical trial results on ClinicalTrials.gov + NCBI PubMed.
    - Enforces canonical Address storage/comparison on beneficiary transfers so mixed-case hex
      spellings never lock ownership.
    - Supports single-stage (10000 bps) or dual-tranche (e.g. 60% results + 40% PubMed) payouts,
      100% per-funder refunds on DEADLINE_MISSED / ORACLE_UNAVAILABLE / ALREADY_PUBLISHED_AT_BASELINE,
      and pull-payment withdrawals with exact wei conservation.
    """

    owner: Address
    oracle: Address
    grant_counter: u256
    grants: TreeMap[str, str]
    grant_ids: DynArray[str]
    pledges: TreeMap[str, u256]
    refund_claimed: TreeMap[str, u256]
    withdrawable: TreeMap[Address, u256]
    total_deposited_wei: u256
    total_withdrawn_wei: u256
    total_withdrawable_wei: u256
    total_active_locked_wei: u256

    def __init__(self, oracle_address: str):
        self.owner = gl.message.sender_address
        self.oracle = Address(oracle_address)
        self.grant_counter = u256(0)
        self.total_deposited_wei = u256(0)
        self.total_withdrawn_wei = u256(0)
        self.total_withdrawable_wei = u256(0)
        self.total_active_locked_wei = u256(0)

    def _read_milestone(self, milestone_id: str) -> dict:
        raw = gl.get_contract_at(self.oracle).view().get_milestone_json(milestone_id)
        if not raw:
            raise ValueError(f"ClinicalTrialOracle milestone not found: {milestone_id}")
        return json.loads(raw)

    def _credit(self, recipient: Address, amount_wei: int) -> None:
        if amount_wei <= 0:
            return
        cur = int(self.withdrawable.get(recipient, u256(0)))
        self.withdrawable[recipient] = u256(cur + amount_wei)
        self.total_withdrawable_wei = u256(int(self.total_withdrawable_wei) + amount_wei)

    @gl.public.write
    def create_grant(self, milestone_id: str, beneficiary: str, results_tranche_bps: int) -> str:
        if not (1000 <= results_tranche_bps <= 10000):
            raise ValueError("results_tranche_bps must be in 1000..10000")
        canon_ben = str(Address(beneficiary))
        ms = self._read_milestone(milestone_id)
        mode = ms["mode"]
        m_status = ms["status"]
        chain_now = parse_chain_datetime_epoch(gl.message_raw.get("datetime", ""))

        if mode == "PROSPECTIVE_BOUNTY":
            if m_status != "BASELINE_ACTIVE":
                raise ValueError(f"Prospective grant requires BASELINE_ACTIVE milestone (status={m_status})")
            if chain_now >= int(ms["deadline_epoch"]):
                raise ValueError("Prospective milestone deadline has already passed")
        else:
            if m_status not in ("PENDING", "VERIFIED_OPEN_RESULTS"):
                raise ValueError(f"Retro grant requires PENDING or VERIFIED_OPEN_RESULTS (status={m_status})")

        self.grant_counter = u256(int(self.grant_counter) + 1)
        gid = f"GRT-{int(self.grant_counter):04d}"
        rec = {
            "grant_id": gid,
            "milestone_id": milestone_id,
            "nct_id": ms["nct_id"],
            "mode": mode,
            "label": ms["label"],
            "deadline_epoch": int(ms["deadline_epoch"]),
            "sponsor": str(gl.message.sender_address),
            "beneficiary": canon_ben,
            "results_tranche_bps": int(results_tranche_bps),
            "total_pledged_wei": "0",
            "funder_count": 0,
            "beneficiary_payout_wei": "0",
            "released_bps": 0,
            "status": "OPEN",
        }
        self.grants[gid] = canonical_json(rec)
        self.grant_ids.append(gid)
        return gid

    @gl.public.write.payable
    def pledge_grant(self, grant_id: str) -> str:
        raw = self.grants.get(grant_id)
        if not raw:
            raise ValueError(f"Grant not found: {grant_id}")
        g = json.loads(raw)
        if g["status"] != "OPEN":
            raise ValueError(f"Grant is not OPEN (status={g['status']})")
        if g["mode"] == "PROSPECTIVE_BOUNTY":
            chain_now = parse_chain_datetime_epoch(gl.message_raw.get("datetime", ""))
            if chain_now >= int(g["deadline_epoch"]):
                raise ValueError("Pledging closed: milestone deadline has passed")

        amt = int(gl.message.value)
        if amt <= 0:
            raise ValueError("Must attach positive native GEN pledge")

        sender_key = str(gl.message.sender_address)
        pkey = f"{grant_id}:{sender_key}"
        prev = int(self.pledges.get(pkey, u256(0)))
        if prev == 0:
            g["funder_count"] = int(g["funder_count"]) + 1
        self.pledges[pkey] = u256(prev + amt)
        g["total_pledged_wei"] = str(int(g["total_pledged_wei"]) + amt)
        self.grants[grant_id] = canonical_json(g)

        self.total_deposited_wei = u256(int(self.total_deposited_wei) + amt)
        self.total_active_locked_wei = u256(int(self.total_active_locked_wei) + amt)
        return f"PLEDGED:{grant_id}:{prev + amt}"

    @gl.public.write
    def transfer_beneficiary(self, grant_id: str, new_beneficiary: str) -> str:
        raw = self.grants.get(grant_id)
        if not raw:
            raise ValueError(f"Grant not found: {grant_id}")
        g = json.loads(raw)
        if g["status"] != "OPEN":
            raise ValueError(f"Cannot transfer beneficiary when grant status={g['status']}")
        # Canonical Address comparison handles mixed-case hex spellings safely
        if Address(g["beneficiary"]) != gl.message.sender_address:
            raise ValueError("Only current beneficiary can transfer grant rights")
        canon_new = str(Address(new_beneficiary))
        g["beneficiary"] = canon_new
        self.grants[grant_id] = canonical_json(g)
        return f"TRANSFERRED:{canon_new}"

    @gl.public.write
    def settle_grant(self, grant_id: str) -> str:
        raw = self.grants.get(grant_id)
        if not raw:
            raise ValueError(f"Grant not found: {grant_id}")
        g = json.loads(raw)
        if g["status"] != "OPEN":
            raise ValueError(f"Grant already settled (status={g['status']})")

        total_pool = int(g["total_pledged_wei"])
        ms = self._read_milestone(g["milestone_id"])
        m_status = ms["status"]

        if m_status in ("PENDING", "BASELINE_ACTIVE"):
            raise ValueError(f"Milestone not yet finalized (status={m_status})")

        if m_status in ("DEADLINE_MISSED", "ORACLE_UNAVAILABLE", "ALREADY_PUBLISHED_AT_BASELINE"):
            g["status"] = "REFUNDABLE"
            self.grants[grant_id] = canonical_json(g)
            return f"REFUNDABLE:{m_status}"

        if m_status != "VERIFIED_OPEN_RESULTS":
            raise ValueError(f"Unexpected milestone status: {m_status}")

        # Credit beneficiary: 100% if both CT+PubMed verified (or single-stage 10000 bps),
        # otherwise results_tranche_bps to beneficiary and remainder refundable proportionally.
        ct_ok = bool(ms.get("ct_verified", False))
        pm_ok = bool(ms.get("pubmed_verified", False))
        tranche_bps = int(g["results_tranche_bps"])

        if ct_ok and (pm_ok or tranche_bps == 10000):
            ben_payout = total_pool
            released_bps = 10000
            g["status"] = "PAID_FULL"
        else:
            ben_payout = (total_pool * tranche_bps) // 10000
            released_bps = tranche_bps
            g["status"] = "PAID_PARTIAL_REFUNDABLE"

        g["beneficiary_payout_wei"] = str(ben_payout)
        g["released_bps"] = released_bps
        self.grants[grant_id] = canonical_json(g)

        if ben_payout > 0:
            self.total_active_locked_wei = u256(int(self.total_active_locked_wei) - ben_payout)
            self._credit(Address(g["beneficiary"]), ben_payout)
        return g["status"]

    @gl.public.write
    def claim_refund(self, grant_id: str) -> str:
        raw = self.grants.get(grant_id)
        if not raw:
            raise ValueError(f"Grant not found: {grant_id}")
        g = json.loads(raw)
        if g["status"] not in ("REFUNDABLE", "PAID_PARTIAL_REFUNDABLE"):
            raise ValueError(f"Grant not refundable (status={g['status']})")

        sender_key = str(gl.message.sender_address)
        pkey = f"{grant_id}:{sender_key}"
        pledge = int(self.pledges.get(pkey, u256(0)))
        if pledge <= 0:
            raise ValueError("No pledge found for caller")
        if int(self.refund_claimed.get(pkey, u256(0))) != 0:
            raise ValueError("Refund already claimed")

        if g["status"] == "REFUNDABLE":
            refund = pledge
        else:
            total_pool = int(g["total_pledged_wei"])
            remaining_pool = total_pool - int(g["beneficiary_payout_wei"])
            refund = (remaining_pool * pledge) // total_pool

        self.refund_claimed[pkey] = u256(1)
        self.total_active_locked_wei = u256(int(self.total_active_locked_wei) - refund)
        self._credit(gl.message.sender_address, refund)
        return f"REFUNDED:{refund}"

    @gl.public.write
    def withdraw(self) -> str:
        caller = gl.message.sender_address
        amount = int(self.withdrawable.get(caller, u256(0)))
        if amount <= 0:
            raise ValueError("Nothing withdrawable for caller")
        self.withdrawable[caller] = u256(0)
        self.total_withdrawable_wei = u256(int(self.total_withdrawable_wei) - amount)
        self.total_withdrawn_wei = u256(int(self.total_withdrawn_wei) + amount)
        _Wallet(caller).emit_transfer(value=u256(amount), on="finalized")
        return f"WITHDRAWN:{amount}"

    @gl.public.view
    def get_grant(self, grant_id: str) -> dict:
        raw = self.grants.get(grant_id)
        if not raw:
            raise ValueError(f"Grant not found: {grant_id}")
        return json.loads(raw)

    @gl.public.view
    def list_grants(self) -> list:
        return [json.loads(self.grants[gid]) for gid in self.grant_ids]

    @gl.public.view
    def get_pledge_wei(self, grant_id: str, account: str) -> str:
        pkey = f"{grant_id}:{str(Address(account))}"
        return str(int(self.pledges.get(pkey, u256(0))))

    @gl.public.view
    def get_withdrawable_wei(self, account: str) -> str:
        return str(int(self.withdrawable.get(Address(account), u256(0))))

    @gl.public.view
    def get_accounting_invariant(self) -> dict:
        dep = int(self.total_deposited_wei)
        wdr = int(self.total_withdrawn_wei)
        wbl = int(self.total_withdrawable_wei)
        lck = int(self.total_active_locked_wei)
        return {
            "total_deposited_wei": str(dep),
            "total_withdrawn_wei": str(wdr),
            "total_withdrawable_wei": str(wbl),
            "total_active_locked_wei": str(lck),
            "invariant_balanced": dep == (wdr + wbl + lck),
        }
