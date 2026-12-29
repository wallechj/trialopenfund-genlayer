# { "Depends": "py-genlayer:1jb45aa8ynh2a9c9xn3b7qqh8sm5q93hwfp7jqmwsfhh8jpz09h6" }

from genlayer import *
from datetime import datetime, timezone
import hashlib
import json
import re
import typing

CT_API_BASE = "https://clinicaltrials.gov/api/v2/studies"
CT_FIELDS = "NCTId,BriefTitle,OverallStatus,HasResults,PrimaryCompletionDate,ResultsFirstPostDate,ReferencePMID,ReferenceType"
PUBMED_ESUMMARY = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi"

ALLOWED_MODES = ("RETRO_VERIFICATION", "PROSPECTIVE_BOUNTY")
NCT_RE = re.compile(r"^NCT\d{8}$")
PMID_RE = re.compile(r"^\d{1,10}$")


def canonical_json(data: typing.Any) -> str:
    return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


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


def parse_iso_utc_epoch(raw_ts: str) -> typing.Tuple[str, int]:
    s = str(raw_ts or "").strip()
    if s.endswith("Z") or s.endswith("z"):
        s = s[:-1]
    if not re.match(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}$", s):
        raise ValueError(f"Deadline must be ISO UTC YYYY-MM-DDTHH:MM:SSZ: {raw_ts}")
    dt = datetime.fromisoformat(s).replace(tzinfo=timezone.utc)
    return s + "Z", int(dt.timestamp())


def parse_clinical_trial_payload(raw_json: str, expected_nct: str, expected_pmid: str = "") -> dict:
    try:
        payload = json.loads(raw_json)
    except Exception:
        return {"ok": False, "error": "ct_malformed_json"}
    if not isinstance(payload, dict):
        return {"ok": False, "error": "ct_unexpected_type"}

    proto = payload.get("protocolSection")
    if not isinstance(proto, dict):
        return {"ok": False, "error": "ct_missing_protocol"}
    ident = proto.get("identificationModule")
    status_mod = proto.get("statusModule")
    if not isinstance(ident, dict) or not isinstance(status_mod, dict):
        return {"ok": False, "error": "ct_missing_modules"}

    nct = str(ident.get("nctId", "")).strip().upper()
    if nct != expected_nct:
        return {"ok": False, "error": f"ct_nct_mismatch:{nct}"}

    brief_title = str(ident.get("briefTitle", "")).strip()[:160]
    overall_status = str(status_mod.get("overallStatus", "")).strip().upper()
    has_results = payload.get("hasResults")
    if not isinstance(has_results, bool):
        return {"ok": False, "error": "ct_missing_has_results_bool"}

    pc_struct = status_mod.get("primaryCompletionDateStruct")
    primary_completion = str(pc_struct.get("date", "")).strip() if isinstance(pc_struct, dict) else ""
    rf_struct = status_mod.get("resultsFirstPostDateStruct")
    results_post_date = str(rf_struct.get("date", "")).strip() if isinstance(rf_struct, dict) else ""

    refs_mod = proto.get("referencesModule")
    refs = refs_mod.get("references", []) if isinstance(refs_mod, dict) else []
    pmids_results = []
    pmids_all = []
    if isinstance(refs, list):
        for r in refs:
            if not isinstance(r, dict):
                continue
            pmid = str(r.get("pmid", "")).strip()
            rtype = str(r.get("type", "")).strip().upper()
            if not PMID_RE.match(pmid):
                continue
            if pmid not in pmids_all:
                pmids_all.append(pmid)
            if rtype in ("RESULTS", "DERIVED") and pmid not in pmids_results:
                pmids_results.append(pmid)

    selected_pmid = ""
    pmid_matched_expected = False
    if expected_pmid:
        if expected_pmid in pmids_all:
            selected_pmid = expected_pmid
            pmid_matched_expected = True
        else:
            selected_pmid = ""
            pmid_matched_expected = False
    elif pmids_results:
        selected_pmid = pmids_results[0]
    elif pmids_all:
        selected_pmid = pmids_all[0]

    return {
        "ok": True,
        "error": "",
        "nct_id": nct,
        "brief_title": brief_title,
        "overall_status": overall_status,
        "has_results": has_results,
        "primary_completion_date": primary_completion,
        "results_first_post_date": results_post_date,
        "reference_count": len(pmids_all),
        "results_ref_count": len(pmids_results),
        "selected_pmid": selected_pmid,
        "pmid_matched_expected": pmid_matched_expected,
    }


def parse_pubmed_summary(raw_json: str, expected_pmid: str) -> dict:
    try:
        payload = json.loads(raw_json)
    except Exception:
        return {"ok": False, "error": "pm_malformed_json"}
    if not isinstance(payload, dict):
        return {"ok": False, "error": "pm_unexpected_type"}
    res = payload.get("result")
    if not isinstance(res, dict):
        return {"ok": False, "error": "pm_missing_result"}
    rec = res.get(expected_pmid)
    if not isinstance(rec, dict):
        return {"ok": False, "error": f"pm_missing_uid:{expected_pmid}"}
    if rec.get("error"):
        return {"ok": False, "error": "pm_record_error"}
    uid = str(rec.get("uid", "")).strip()
    if uid != expected_pmid:
        return {"ok": False, "error": f"pm_uid_mismatch:{uid}"}

    doi = ""
    articleids = rec.get("articleids", [])
    if isinstance(articleids, list):
        for aid in articleids:
            if isinstance(aid, dict) and str(aid.get("idtype", "")).lower() == "doi":
                doi = str(aid.get("value", "")).strip()[:80]
                break

    return {
        "ok": True,
        "error": "",
        "pmid": uid,
        "title": str(rec.get("title", "")).strip()[:160],
        "journal": str(rec.get("source", "")).strip()[:80],
        "pubdate": str(rec.get("pubdate", "")).strip()[:40],
        "doi": doi,
    }


def evaluate_trial_milestone(
    mode: str,
    ct_parsed: dict,
    pm_parsed: typing.Optional[dict],
    require_pubmed: bool,
    expected_pmid: str,
    chain_now: int,
    deadline_epoch: int,
    stage: str,
) -> dict:
    """
    Pure deterministic evaluator for ClinicalTrials.gov x NCBI PubMed open-results milestones.
    stage in ('baseline', 'verify').
    """
    if not ct_parsed["ok"]:
        return {
            "status": "ORACLE_UNAVAILABLE",
            "reason": ct_parsed["error"],
            "ct_verified": False,
            "pubmed_verified": False,
        }

    if stage == "baseline":
        if ct_parsed["has_results"]:
            return {
                "status": "ALREADY_PUBLISHED_AT_BASELINE",
                "reason": "study_already_has_results_before_bounty_baseline",
                "ct_verified": True,
                "pubmed_verified": False,
                "overall_status": ct_parsed["overall_status"],
                "has_results": True,
                "brief_title": ct_parsed["brief_title"],
            }
        return {
            "status": "BASELINE_ACTIVE",
            "reason": "clean_baseline_no_results_posted",
            "ct_verified": True,
            "pubmed_verified": False,
            "overall_status": ct_parsed["overall_status"],
            "has_results": False,
            "brief_title": ct_parsed["brief_title"],
        }

    # Verify stage
    has_res = bool(ct_parsed["has_results"])
    ct_ok_status = ct_parsed["overall_status"] == "COMPLETED"
    ct_results_posted = has_res and ct_ok_status

    if not ct_results_posted:
        if mode == "PROSPECTIVE_BOUNTY" and chain_now <= deadline_epoch:
            return {
                "status": "BASELINE_ACTIVE",
                "reason": f"results_not_posted_yet:{ct_parsed['overall_status']}:hasResults={has_res}",
                "ct_verified": False,
                "pubmed_verified": False,
                "overall_status": ct_parsed["overall_status"],
                "has_results": has_res,
                "brief_title": ct_parsed["brief_title"],
                "results_first_post_date": ct_parsed["results_first_post_date"],
            }
        return {
            "status": "DEADLINE_MISSED",
            "reason": f"results_missing:{ct_parsed['overall_status']}:hasResults={has_res}",
            "ct_verified": False,
            "pubmed_verified": False,
            "overall_status": ct_parsed["overall_status"],
            "has_results": has_res,
            "brief_title": ct_parsed["brief_title"],
            "results_first_post_date": ct_parsed["results_first_post_date"],
        }

    pubmed_verified = False
    pm_title = ""
    pm_journal = ""
    pm_pubdate = ""
    pm_doi = ""
    target_pmid = expected_pmid if expected_pmid else ct_parsed["selected_pmid"]

    if require_pubmed:
        if expected_pmid and not ct_parsed["pmid_matched_expected"]:
            if mode == "PROSPECTIVE_BOUNTY" and chain_now <= deadline_epoch:
                return {
                    "status": "BASELINE_ACTIVE",
                    "reason": "expected_pmid_not_cited_on_trial_yet",
                    "ct_verified": True,
                    "pubmed_verified": False,
                    "overall_status": ct_parsed["overall_status"],
                    "has_results": has_res,
                    "brief_title": ct_parsed["brief_title"],
                    "results_first_post_date": ct_parsed["results_first_post_date"],
                }
            return {
                "status": "ORACLE_UNAVAILABLE",
                "reason": "expected_pmid_not_cited_in_clinicaltrials",
                "ct_verified": True,
                "pubmed_verified": False,
                "overall_status": ct_parsed["overall_status"],
                "has_results": has_res,
                "brief_title": ct_parsed["brief_title"],
                "results_first_post_date": ct_parsed["results_first_post_date"],
            }
        if not target_pmid:
            if mode == "PROSPECTIVE_BOUNTY" and chain_now <= deadline_epoch:
                return {
                    "status": "BASELINE_ACTIVE",
                    "reason": "no_pubmed_reference_listed_yet",
                    "ct_verified": True,
                    "pubmed_verified": False,
                    "overall_status": ct_parsed["overall_status"],
                    "has_results": has_res,
                    "brief_title": ct_parsed["brief_title"],
                    "results_first_post_date": ct_parsed["results_first_post_date"],
                }
            return {
                "status": "ORACLE_UNAVAILABLE",
                "reason": "no_pubmed_pmid_available_for_cross_check",
                "ct_verified": True,
                "pubmed_verified": False,
                "overall_status": ct_parsed["overall_status"],
                "has_results": has_res,
                "brief_title": ct_parsed["brief_title"],
                "results_first_post_date": ct_parsed["results_first_post_date"],
            }
        if pm_parsed is None or not pm_parsed.get("ok"):
            return {
                "status": "ORACLE_UNAVAILABLE",
                "reason": pm_parsed.get("error", "pm_missing_response") if isinstance(pm_parsed, dict) else "pm_not_fetched",
                "ct_verified": True,
                "pubmed_verified": False,
                "overall_status": ct_parsed["overall_status"],
                "has_results": has_res,
                "brief_title": ct_parsed["brief_title"],
                "results_first_post_date": ct_parsed["results_first_post_date"],
                "selected_pmid": target_pmid,
            }
        pubmed_verified = True
        pm_title = pm_parsed["title"]
        pm_journal = pm_parsed["journal"]
        pm_pubdate = pm_parsed["pubdate"]
        pm_doi = pm_parsed["doi"]
    elif pm_parsed is not None and pm_parsed.get("ok"):
        pubmed_verified = True
        pm_title = pm_parsed["title"]
        pm_journal = pm_parsed["journal"]
        pm_pubdate = pm_parsed["pubdate"]
        pm_doi = pm_parsed["doi"]

    return {
        "status": "VERIFIED_OPEN_RESULTS",
        "reason": "ct_and_pubmed_verified" if pubmed_verified else "ct_results_verified",
        "ct_verified": True,
        "pubmed_verified": pubmed_verified,
        "overall_status": ct_parsed["overall_status"],
        "has_results": has_res,
        "brief_title": ct_parsed["brief_title"],
        "primary_completion_date": ct_parsed["primary_completion_date"],
        "results_first_post_date": ct_parsed["results_first_post_date"],
        "reference_count": ct_parsed["reference_count"],
        "selected_pmid": target_pmid,
        "pubmed_title": pm_title,
        "pubmed_journal": pm_journal,
        "pubmed_pubdate": pm_pubdate,
        "pubmed_doi": pm_doi,
    }


class ClinicalTrialOracle(gl.Contract):
    """
    Dual-Source DeSci Clinical Trial Transparency Oracle (NIH ClinicalTrials.gov v2 x NCBI PubMed).

    Verifies clinical study results publication and peer-reviewed PubMed indexing inside
    gl.eq_principle.strict_eq with baseline anti-farming guards for prospective bounties,
    retroactive verification for completed studies, and fail-closed ORACLE_UNAVAILABLE protection.
    """

    owner: Address
    milestone_counter: u256
    milestones: TreeMap[str, str]
    milestone_ids: DynArray[str]

    def __init__(self):
        self.owner = gl.message.sender_address
        self.milestone_counter = u256(0)

    @gl.public.write
    def register_trial_milestone(
        self,
        nct_id: str,
        mode: str,
        deadline_iso_utc: str,
        require_pubmed: bool,
        expected_pmid: str,
        label: str,
    ) -> str:
        norm_nct = str(nct_id or "").strip().upper()
        if not NCT_RE.match(norm_nct):
            raise ValueError(f"Invalid NCT ID format '{nct_id}' (expected NCT########)")
        norm_mode = str(mode or "").strip().upper()
        if norm_mode not in ALLOWED_MODES:
            raise ValueError(f"Invalid mode '{mode}'; allowed: {', '.join(ALLOWED_MODES)}")
        norm_pmid = str(expected_pmid or "").strip()
        if norm_pmid and not PMID_RE.match(norm_pmid):
            raise ValueError(f"Invalid PubMed PMID '{expected_pmid}'")
        clean_label = str(label or "").strip()
        if not (1 <= len(clean_label) <= 100):
            raise ValueError("label must be 1..100 characters")

        dl_iso, dl_ep = parse_iso_utc_epoch(deadline_iso_utc)
        chain_now = parse_chain_datetime_epoch(gl.message_raw.get("datetime", ""))
        if norm_mode == "PROSPECTIVE_BOUNTY" and dl_ep <= chain_now:
            raise ValueError("PROSPECTIVE_BOUNTY deadline must be in the future")

        self.milestone_counter = u256(int(self.milestone_counter) + 1)
        mid = f"TRIAL-{int(self.milestone_counter):04d}"
        rec = {
            "milestone_id": mid,
            "nct_id": norm_nct,
            "mode": norm_mode,
            "label": clean_label,
            "deadline_iso_utc": dl_iso,
            "deadline_epoch": dl_ep,
            "require_pubmed": bool(require_pubmed),
            "expected_pmid": norm_pmid,
            "status": "PENDING",
            "reason": "",
            "baseline_captured_epoch": 0,
            "baseline_has_results": False,
            "ct_verified": False,
            "pubmed_verified": False,
            "overall_status": "",
            "has_results": False,
            "brief_title": "",
            "primary_completion_date": "",
            "results_first_post_date": "",
            "reference_count": 0,
            "selected_pmid": norm_pmid,
            "pubmed_title": "",
            "pubmed_journal": "",
            "pubmed_pubdate": "",
            "pubmed_doi": "",
            "verified_at_epoch": 0,
            "evidence_hash": "",
        }
        self.milestones[mid] = canonical_json(rec)
        self.milestone_ids.append(mid)
        return mid

    @gl.public.write
    def capture_baseline(self, milestone_id: str) -> str:
        raw = self.milestones.get(milestone_id)
        if not raw:
            raise ValueError(f"Milestone not found: {milestone_id}")
        rec = json.loads(raw)
        if rec["mode"] != "PROSPECTIVE_BOUNTY":
            raise ValueError("capture_baseline is only for PROSPECTIVE_BOUNTY milestones")
        if rec["status"] != "PENDING":
            raise ValueError(f"Baseline already handled (status={rec['status']})")

        chain_now = parse_chain_datetime_epoch(gl.message_raw.get("datetime", ""))
        if chain_now >= int(rec["deadline_epoch"]):
            raise ValueError("Cannot capture baseline at or after deadline")

        nct_id = rec["nct_id"]
        exp_pmid = rec["expected_pmid"]
        dl_ep = int(rec["deadline_epoch"])
        ct_url = f"{CT_API_BASE}/{nct_id}?fields={CT_FIELDS}"

        def fetch_baseline() -> str:
            r_ct = gl.nondet.web.get(ct_url)
            if r_ct.status != 200:
                ct_p = {"ok": False, "error": f"ct_http_{r_ct.status}"}
            else:
                ct_p = parse_clinical_trial_payload(r_ct.body.decode("utf-8", errors="replace"), nct_id, exp_pmid)
            return canonical_json(
                evaluate_trial_milestone("PROSPECTIVE_BOUNTY", ct_p, None, False, exp_pmid, chain_now, dl_ep, "baseline")
            )

        res = json.loads(gl.eq_principle.strict_eq(fetch_baseline))
        rec["status"] = str(res["status"])
        rec["reason"] = str(res.get("reason", ""))
        rec["overall_status"] = str(res.get("overall_status", ""))
        rec["has_results"] = bool(res.get("has_results", False))
        rec["baseline_has_results"] = bool(res.get("has_results", False))
        rec["brief_title"] = str(res.get("brief_title", ""))
        rec["baseline_captured_epoch"] = chain_now

        if rec["status"] == "ALREADY_PUBLISHED_AT_BASELINE":
            rec["verified_at_epoch"] = chain_now
            rec["evidence_hash"] = sha256_hex(
                canonical_json({"milestone_id": milestone_id, "nct_id": nct_id, "status": rec["status"]})
            )

        self.milestones[milestone_id] = canonical_json(rec)
        return rec["status"]

    @gl.public.write
    def verify_milestone(self, milestone_id: str) -> str:
        raw = self.milestones.get(milestone_id)
        if not raw:
            raise ValueError(f"Milestone not found: {milestone_id}")
        rec = json.loads(raw)
        mode = rec["mode"]
        status = rec["status"]

        if mode == "PROSPECTIVE_BOUNTY" and status != "BASELINE_ACTIVE":
            raise ValueError(f"PROSPECTIVE_BOUNTY requires BASELINE_ACTIVE (status={status})")
        if mode == "RETRO_VERIFICATION" and status != "PENDING":
            raise ValueError(f"RETRO_VERIFICATION already finalized (status={status})")

        chain_now = parse_chain_datetime_epoch(gl.message_raw.get("datetime", ""))
        nct_id = rec["nct_id"]
        exp_pmid = rec["expected_pmid"]
        req_pm = bool(rec["require_pubmed"])
        dl_ep = int(rec["deadline_epoch"])
        ct_url = f"{CT_API_BASE}/{nct_id}?fields={CT_FIELDS}"

        def fetch_verify() -> str:
            r_ct = gl.nondet.web.get(ct_url)
            if r_ct.status != 200:
                ct_p = {"ok": False, "error": f"ct_http_{r_ct.status}"}
                return canonical_json(
                    evaluate_trial_milestone(mode, ct_p, None, req_pm, exp_pmid, chain_now, dl_ep, "verify")
                )
            ct_p = parse_clinical_trial_payload(r_ct.body.decode("utf-8", errors="replace"), nct_id, exp_pmid)
            pm_p = None
            target_pmid = exp_pmid if exp_pmid else ct_p.get("selected_pmid", "")
            should_fetch_pm = ct_p.get("ok") and ct_p.get("has_results") and target_pmid and (req_pm or bool(target_pmid))
            if should_fetch_pm and (not exp_pmid or ct_p.get("pmid_matched_expected")):
                pm_url = f"{PUBMED_ESUMMARY}?db=pubmed&id={target_pmid}&retmode=json"
                r_pm = gl.nondet.web.get(pm_url)
                if r_pm.status != 200:
                    pm_p = {"ok": False, "error": f"pm_http_{r_pm.status}"}
                else:
                    pm_p = parse_pubmed_summary(r_pm.body.decode("utf-8", errors="replace"), target_pmid)

            return canonical_json(
                evaluate_trial_milestone(mode, ct_p, pm_p, req_pm, exp_pmid, chain_now, dl_ep, "verify")
            )

        res = json.loads(gl.eq_principle.strict_eq(fetch_verify))
        new_status = str(res["status"])
        rec["status"] = new_status
        rec["reason"] = str(res.get("reason", ""))
        rec["ct_verified"] = bool(res.get("ct_verified", False))
        rec["pubmed_verified"] = bool(res.get("pubmed_verified", False))
        rec["overall_status"] = str(res.get("overall_status", rec["overall_status"]))
        rec["has_results"] = bool(res.get("has_results", rec["has_results"]))
        if res.get("brief_title"):
            rec["brief_title"] = str(res["brief_title"])
        if res.get("primary_completion_date"):
            rec["primary_completion_date"] = str(res["primary_completion_date"])
        if res.get("results_first_post_date"):
            rec["results_first_post_date"] = str(res["results_first_post_date"])
        if res.get("reference_count") is not None:
            rec["reference_count"] = int(res.get("reference_count", 0))
        if res.get("selected_pmid"):
            rec["selected_pmid"] = str(res["selected_pmid"])
        if res.get("pubmed_title"):
            rec["pubmed_title"] = str(res["pubmed_title"])
        if res.get("pubmed_journal"):
            rec["pubmed_journal"] = str(res["pubmed_journal"])
        if res.get("pubmed_pubdate"):
            rec["pubmed_pubdate"] = str(res["pubmed_pubdate"])
        if res.get("pubmed_doi"):
            rec["pubmed_doi"] = str(res["pubmed_doi"])

        if new_status in ("VERIFIED_OPEN_RESULTS", "DEADLINE_MISSED", "ORACLE_UNAVAILABLE"):
            rec["verified_at_epoch"] = chain_now
            rec["evidence_hash"] = sha256_hex(
                canonical_json(
                    {
                        "milestone_id": milestone_id,
                        "nct_id": nct_id,
                        "status": new_status,
                        "ct_verified": rec["ct_verified"],
                        "pubmed_verified": rec["pubmed_verified"],
                        "selected_pmid": rec["selected_pmid"],
                        "results_first_post_date": rec["results_first_post_date"],
                    }
                )
            )

        self.milestones[milestone_id] = canonical_json(rec)
        return new_status

    @gl.public.view
    def get_milestone_json(self, milestone_id: str) -> str:
        return self.milestones.get(milestone_id, "")

    @gl.public.view
    def get_milestone(self, milestone_id: str) -> dict:
        raw = self.milestones.get(milestone_id)
        if not raw:
            raise ValueError(f"Milestone not found: {milestone_id}")
        return json.loads(raw)

    @gl.public.view
    def list_milestones(self) -> list:
        return [json.loads(self.milestones[mid]) for mid in self.milestone_ids]
