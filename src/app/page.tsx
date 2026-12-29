"use client";

import React, { useCallback, useEffect, useMemo, useState } from "react";
import {
  ArrowDownToLine,
  BookOpen,
  CheckCircle2,
  ExternalLink,
  FlaskConical,
  Loader2,
  RefreshCw,
  Search,
  ShieldAlert,
  ShieldCheck,
  Wallet,
} from "lucide-react";
import {
  connectInjectedWallet,
  createTempRole,
  formatError,
  formatGen,
  fundStudioAccount,
  getNativeBalanceWei,
  isValidAddress,
  NetworkKey,
  parseGenToWei,
  readContractView,
  RoleSigner,
  TxLifecycleState,
  writeWithSigner,
} from "@/lib/genlayer";

const DEFAULT_ORACLE = "0x1A8B143264c6F59597149f249f18562E25ABC9f0";
const DEFAULT_VAULT = "0x0613f82C561dD454Ef0237F2e471E7271544bBf8";

interface TrialMilestone {
  milestone_id: string;
  nct_id: string;
  mode: string;
  label: string;
  deadline_iso_utc: string;
  require_pubmed: boolean;
  expected_pmid: string;
  status: string;
  reason: string;
  baseline_has_results: boolean;
  ct_verified: boolean;
  pubmed_verified: boolean;
  overall_status: string;
  has_results: boolean;
  brief_title: string;
  results_first_post_date: string;
  reference_count: number;
  selected_pmid: string;
  pubmed_title: string;
  pubmed_journal: string;
  pubmed_pubdate: string;
  pubmed_doi: string;
}

interface GrantRecord {
  grant_id: string;
  milestone_id: string;
  nct_id: string;
  mode: string;
  label: string;
  sponsor: string;
  beneficiary: string;
  results_tranche_bps: number;
  total_pledged_wei: string;
  funder_count: number;
  beneficiary_payout_wei: string;
  released_bps: number;
  status: string;
}

interface InvariantState {
  total_deposited_wei: string;
  total_withdrawn_wei: string;
  total_withdrawable_wei: string;
  total_active_locked_wei: string;
  invariant_balanced: boolean;
}

interface TrialApiData {
  ok: boolean;
  nctId: string;
  briefTitle: string;
  overallStatus: string;
  hasResults: boolean;
  primaryCompletionDate: string;
  resultsFirstPostDate: string;
  referenceCount: number;
  resultsRefCount: number;
  pubmed: {
    pmid: string;
    title: string;
    journal: string;
    pubdate: string;
    doi: string;
    url: string;
  } | null;
  error?: string;
}

function shortAddr(addr: string): string {
  if (!addr || addr.length < 12) return addr || "—";
  return `${addr.slice(0, 6)}…${addr.slice(-4)}`;
}

export default function TrialOpenFundPage() {
  const [network, setNetwork] = useState<NetworkKey>("studionet");
  const [oracleAddr, setOracleAddr] = useState(DEFAULT_ORACLE);
  const [vaultAddr, setVaultAddr] = useState(DEFAULT_VAULT);

  const [roles, setRoles] = useState<RoleSigner[]>([]);
  const [activeRoleId, setActiveRoleId] = useState("sponsor");
  const [balances, setBalances] = useState<Record<string, bigint>>({});
  const [withdrawableWei, setWithdrawableWei] = useState("0");

  const [milestones, setMilestones] = useState<TrialMilestone[]>([]);
  const [grants, setGrants] = useState<GrantRecord[]>([]);
  const [invariant, setInvariant] = useState<InvariantState | null>(null);
  const [loadingChain, setLoadingChain] = useState(false);

  const [lookupNct, setLookupNct] = useState("NCT04368728");
  const [trialData, setTrialData] = useState<TrialApiData | null>(null);
  const [loadingTrial, setLoadingTrial] = useState(false);

  // Simulator state
  const [simPoolGen, setSimPoolGen] = useState(1.0);
  const [simTranchePct, setSimTranchePct] = useState(60);
  const [simCtOk, setSimCtOk] = useState(true);
  const [simPmOk, setSimPmOk] = useState(true);

  // On-chain forms
  const [mNct, setMNct] = useState("NCT07769606");
  const [mMode, setMMode] = useState<"RETRO_VERIFICATION" | "PROSPECTIVE_BOUNTY">("PROSPECTIVE_BOUNTY");
  const [mDeadline, setMDeadline] = useState("2027-12-31T23:59:59Z");
  const [mReqPm, setMReqPm] = useState(false);
  const [mPmid, setMPmid] = useState("");
  const [mLabel, setMLabel] = useState("Urine Research Biobank Open-Data Bounty");

  const [gMsId, setGMsId] = useState("TRIAL-0003");
  const [gBen, setGBen] = useState("");
  const [gTrancheBps, setGTrancheBps] = useState("6000");
  const [pledgeGen, setPledgeGen] = useState("0.20");
  const [transferTarget, setTransferTarget] = useState("");

  const [txState, setTxState] = useState<TxLifecycleState>({
    stage: "idle",
    action: "",
    message: "Ready to verify clinical trial open-results milestones on GenLayer StudioNet.",
  });

  useEffect(() => {
    const r = [
      createTempRole("sponsor", "Research Sponsor", "tof_v1"),
      createTempRole("dao", "Patient Advocacy DAO", "tof_v1"),
      createTempRole("investigator", "Trial Investigator", "tof_v1"),
    ];
    setRoles(r);
    setGBen(r[2].address);
    setTransferTarget(r[1].address);
  }, []);

  const activeSigner = useMemo(
    () => roles.find((r) => r.id === activeRoleId) ?? roles[0] ?? null,
    [roles, activeRoleId]
  );

  const refreshBalances = useCallback(async () => {
    if (!roles.length) return;
    const entries = await Promise.all(roles.map(async (r) => [r.id, await getNativeBalanceWei(r.address)] as const));
    setBalances(Object.fromEntries(entries));
    if (activeSigner && isValidAddress(vaultAddr)) {
      try {
        const w = await readContractView<string>(network, vaultAddr, "get_withdrawable_wei", [activeSigner.address]);
        setWithdrawableWei(String(w || "0"));
      } catch {
        setWithdrawableWei("0");
      }
    }
  }, [roles, activeSigner, vaultAddr, network]);

  const refreshChain = useCallback(async () => {
    if (!isValidAddress(oracleAddr) || !isValidAddress(vaultAddr)) return;
    setLoadingChain(true);
    try {
      const [ms, gs, inv] = await Promise.all([
        readContractView<TrialMilestone[]>(network, oracleAddr, "list_milestones"),
        readContractView<GrantRecord[]>(network, vaultAddr, "list_grants"),
        readContractView<InvariantState>(network, vaultAddr, "get_accounting_invariant"),
      ]);
      const mList = Array.isArray(ms) ? ms : [];
      setMilestones(mList);
      setGrants(Array.isArray(gs) ? gs : []);
      setInvariant(inv ?? null);
      const activeMs = [...mList].reverse().find((m) => m.status === "BASELINE_ACTIVE" || m.status === "PENDING");
      if (activeMs) setGMsId(activeMs.milestone_id);
    } catch (err) {
      setTxState({ stage: "error", action: "Sync Chain", message: formatError(err, "Failed to read StudioNet state.") });
    } finally {
      setLoadingChain(false);
    }
  }, [network, oracleAddr, vaultAddr]);

  const fetchTrial = useCallback(async (nct: string) => {
    setLoadingTrial(true);
    try {
      const res = await fetch(`/api/trial?nct=${encodeURIComponent(nct)}`, { cache: "no-store" });
      setTrialData((await res.json()) as TrialApiData);
    } catch {
      // ignore transient telemetry error
    } finally {
      setLoadingTrial(false);
    }
  }, []);

  useEffect(() => {
    refreshChain();
  }, [refreshChain]);

  useEffect(() => {
    refreshBalances();
  }, [refreshBalances]);

  useEffect(() => {
    fetchTrial("NCT04368728");
  }, [fetchTrial]);

  const simOutcome = useMemo(() => {
    if (!simCtOk) return { status: "REFUNDABLE", investigator: 0, refund: simPoolGen, note: "100% returned to sponsors" };
    if (simPmOk || simTranchePct === 100) {
      return { status: "PAID_FULL", investigator: simPoolGen, refund: 0, note: "Dual-source verified release" };
    }
    const inv = (simPoolGen * simTranchePct) / 100;
    return { status: "PAID_PARTIAL_REFUNDABLE", investigator: inv, refund: simPoolGen - inv, note: "Results tranche released; PubMed tranche refunded" };
  }, [simPoolGen, simTranchePct, simCtOk, simPmOk]);

  const handleConnectWallet = async () => {
    try {
      const w = await connectInjectedWallet();
      setRoles((prev) => [...prev.filter((r) => r.id !== "wallet"), w]);
      setActiveRoleId("wallet");
      setTxState({ stage: "finalized", action: "Connect Wallet", message: `Connected ${shortAddr(w.address)}` });
    } catch (err) {
      setTxState({ stage: "error", action: "Connect Wallet", message: formatError(err) });
    }
  };

  const handleFund = async () => {
    if (!activeSigner) return;
    setTxState({ stage: "pending", action: "StudioNet Faucet", message: `Funding ${activeSigner.label} (+25 GEN)...` });
    try {
      await fundStudioAccount(activeSigner.address, 25);
      await refreshBalances();
      setTxState({ stage: "finalized", action: "StudioNet Faucet", message: `Funded ${activeSigner.label} (+25 GEN).` });
    } catch (err) {
      setTxState({ stage: "error", action: "StudioNet Faucet", message: formatError(err) });
    }
  };

  const runWrite = async (contractAddress: string, functionName: string, args: unknown[], actionLabel: string, valueWei: bigint = 0n) => {
    if (!activeSigner) return;
    if (!isValidAddress(contractAddress)) {
      setTxState({ stage: "error", action: actionLabel, message: "Invalid contract address." });
      return;
    }
    try {
      await writeWithSigner({
        network,
        contractAddress,
        signer: activeSigner,
        functionName,
        args,
        valueWei,
        actionLabel,
        onProgress: setTxState,
      });
      await Promise.all([refreshChain(), refreshBalances()]);
    } catch (err) {
      setTxState({ stage: "error", action: actionLabel, message: formatError(err) });
    }
  };

  return (
    <div className="min-h-screen pb-16">
      {/* Header */}
      <header className="sticky top-0 z-30 border-b border-emerald-200/80 bg-white/90 backdrop-blur-md">
        <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-3 px-4 py-3 sm:px-6">
          <div className="flex items-center gap-3">
            <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-gradient-to-br from-emerald-600 to-teal-800 text-white shadow-sm">
              <FlaskConical className="h-5 w-5" />
            </div>
            <div>
              <div className="flex items-center gap-2">
                <h1 className="text-lg font-bold tracking-tight text-stone-900">TrialOpenFund</h1>
                <span className="rounded-full bg-emerald-50 px-2.5 py-0.5 text-xs font-semibold text-emerald-800 ring-1 ring-emerald-200">
                  ClinicalTrials.gov × PubMed
                </span>
              </div>
              <p className="text-xs text-stone-600">
                DeSci Clinical Trial Open-Results Grant Escrow on GenLayer
              </p>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <select
              value={network}
              onChange={(e) => setNetwork(e.target.value as NetworkKey)}
              className="rounded-lg border border-stone-300 bg-white px-2.5 py-1.5 text-xs font-medium text-stone-700"
            >
              <option value="studionet">StudioNet (Chain 61999)</option>
              <option value="testnetBradbury">Testnet Bradbury</option>
            </select>
            <a
              href={`https://explorer-studio.genlayer.com/address/${oracleAddr}`}
              target="_blank"
              rel="noreferrer"
              className="inline-flex items-center gap-1 rounded-lg border border-emerald-200 bg-emerald-50 px-2.5 py-1.5 text-xs font-medium text-emerald-900 hover:bg-emerald-100"
            >
              Oracle {shortAddr(oracleAddr)} <ExternalLink className="h-3 w-3" />
            </a>
            <a
              href={`https://explorer-studio.genlayer.com/address/${vaultAddr}`}
              target="_blank"
              rel="noreferrer"
              className="inline-flex items-center gap-1 rounded-lg border border-teal-200 bg-teal-50 px-2.5 py-1.5 text-xs font-medium text-teal-900 hover:bg-teal-100"
            >
              Vault {shortAddr(vaultAddr)} <ExternalLink className="h-3 w-3" />
            </a>
            <button
              onClick={() => {
                refreshChain();
                refreshBalances();
              }}
              className="inline-flex items-center gap-1.5 rounded-lg bg-stone-900 px-3 py-1.5 text-xs font-semibold text-white hover:bg-stone-800"
            >
              <RefreshCw className={`h-3.5 w-3.5 ${loadingChain ? "animate-spin" : ""}`} /> Sync Chain
            </button>
          </div>
        </div>
      </header>

      <main className="mx-auto max-w-7xl space-y-6 px-4 pt-6 sm:px-6">
        {/* Role Bar */}
        <section className="rounded-2xl border border-stone-200 bg-white p-4 shadow-sm">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex flex-wrap items-center gap-2">
              <span className="text-xs font-semibold uppercase tracking-wider text-stone-500">Active Role:</span>
              {roles.map((r) => {
                const active = r.id === activeSigner?.id;
                return (
                  <button
                    key={r.id}
                    onClick={() => setActiveRoleId(r.id)}
                    className={`rounded-xl px-3 py-1.5 text-xs font-semibold transition ${
                      active
                        ? "bg-emerald-700 text-white shadow-sm"
                        : "border border-stone-200 bg-stone-50 text-stone-700 hover:bg-stone-100"
                    }`}
                  >
                    {r.label} · {shortAddr(r.address)} ({formatGen(balances[r.id] ?? 0n)})
                  </button>
                );
              })}
              <button
                onClick={handleConnectWallet}
                className="inline-flex items-center gap-1 rounded-xl border border-stone-300 bg-white px-3 py-1.5 text-xs font-semibold text-stone-700 hover:bg-stone-50"
              >
                <Wallet className="h-3.5 w-3.5" /> EVM Wallet
              </button>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              {network === "studionet" && (
                <button
                  onClick={handleFund}
                  className="rounded-xl bg-teal-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-teal-700"
                >
                  +25 GEN Faucet
                </button>
              )}
              <button
                onClick={() => runWrite(vaultAddr, "withdraw", [], "Withdraw Pull-Payment")}
                disabled={BigInt(withdrawableWei || "0") === 0n}
                className="inline-flex items-center gap-1.5 rounded-xl bg-emerald-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-emerald-700 disabled:cursor-not-allowed disabled:bg-stone-200 disabled:text-stone-500"
              >
                <ArrowDownToLine className="h-3.5 w-3.5" /> Withdraw ({formatGen(withdrawableWei)})
              </button>
            </div>
          </div>

          <div className="mt-3 flex flex-wrap items-center justify-between gap-2 rounded-xl border border-stone-200 bg-stone-50 px-3 py-2 text-xs">
            <div className="flex items-center gap-2">
              {txState.stage === "pending" || txState.stage === "preparing" || txState.stage === "signing" ? (
                <Loader2 className="h-4 w-4 animate-spin text-emerald-600" />
              ) : txState.stage === "error" ? (
                <ShieldAlert className="h-4 w-4 text-rose-600" />
              ) : (
                <CheckCircle2 className="h-4 w-4 text-emerald-600" />
              )}
              <span className="font-semibold text-stone-800">{txState.action || "Status"}:</span>
              <span className={txState.stage === "error" ? "text-rose-700" : "text-stone-600"}>{txState.message}</span>
            </div>
            {txState.hash && (
              <a
                href={`https://explorer-studio.genlayer.com/tx/${txState.hash}`}
                target="_blank"
                rel="noreferrer"
                className="inline-flex items-center gap-1 font-mono text-emerald-700 underline"
              >
                {shortAddr(txState.hash)} <ExternalLink className="h-3 w-3" />
              </a>
            )}
          </div>
        </section>

        {/* Live ClinicalTrials.gov + PubMed Inspector & Tranche Simulator */}
        <section className="grid gap-6 lg:grid-cols-12">
          <div className="rounded-2xl border border-emerald-200 bg-white p-5 shadow-sm lg:col-span-7">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <h2 className="flex items-center gap-2 text-base font-bold text-stone-900">
                  <BookOpen className="h-4 w-4 text-emerald-700" /> Live NIH ClinicalTrials.gov × NCBI PubMed Feed
                </h2>
                <p className="text-xs text-stone-500">
                  Compact v2 fields endpoint cross-checked against PubMed E-utilities esummary.
                </p>
              </div>
              <div className="flex items-center gap-1.5">
                <button
                  onClick={() => {
                    setLookupNct("NCT04368728");
                    fetchTrial("NCT04368728");
                  }}
                  className="rounded-lg bg-emerald-50 px-2 py-1 text-[11px] font-semibold text-emerald-800 hover:bg-emerald-100"
                >
                  NCT04368728
                </button>
                <button
                  onClick={() => {
                    setLookupNct("NCT07769606");
                    fetchTrial("NCT07769606");
                  }}
                  className="rounded-lg bg-amber-50 px-2 py-1 text-[11px] font-semibold text-amber-800 hover:bg-amber-100"
                >
                  NCT07769606
                </button>
              </div>
            </div>

            <div className="mt-3 flex gap-2">
              <input
                value={lookupNct}
                onChange={(e) => setLookupNct(e.target.value.toUpperCase())}
                placeholder="Enter NCT ID (e.g. NCT04368728)"
                className="flex-1 rounded-xl border border-stone-300 px-3 py-1.5 font-mono text-xs"
              />
              <button
                onClick={() => fetchTrial(lookupNct)}
                className="inline-flex items-center gap-1 rounded-xl bg-emerald-700 px-3 py-1.5 text-xs font-semibold text-white hover:bg-emerald-800"
              >
                <Search className="h-3.5 w-3.5" /> Lookup
              </button>
            </div>

            {loadingTrial || !trialData ? (
              <div className="flex h-40 items-center justify-center text-sm text-stone-500">
                <Loader2 className="mr-2 h-4 w-4 animate-spin" /> Querying NIH ClinicalTrials.gov &amp; PubMed...
              </div>
            ) : !trialData.ok ? (
              <div className="mt-4 rounded-xl bg-rose-50 p-3 text-xs text-rose-700">{trialData.error}</div>
            ) : (
              <div className="mt-4 space-y-3 text-xs">
                <div className="rounded-xl border border-stone-200 bg-stone-50 p-3.5">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="font-mono font-bold text-emerald-800">{trialData.nctId}</span>
                    <div className="flex gap-1.5">
                      <span className="rounded-full bg-stone-200 px-2 py-0.5 text-[11px] font-bold text-stone-800">
                        {trialData.overallStatus}
                      </span>
                      <span
                        className={`rounded-full px-2 py-0.5 text-[11px] font-bold ${
                          trialData.hasResults ? "bg-emerald-100 text-emerald-800" : "bg-amber-100 text-amber-800"
                        }`}
                      >
                        hasResults: {String(trialData.hasResults)}
                      </span>
                    </div>
                  </div>
                  <p className="mt-1.5 font-medium text-stone-800">{trialData.briefTitle}</p>
                  <div className="mt-2 grid grid-cols-3 gap-2 text-[11px] text-stone-600 mono-num">
                    <div>Primary Comp: <strong>{trialData.primaryCompletionDate || "—"}</strong></div>
                    <div>Results Posted: <strong>{trialData.resultsFirstPostDate || "Not posted"}</strong></div>
                    <div>Refs / Derived: <strong>{trialData.referenceCount} / {trialData.resultsRefCount}</strong></div>
                  </div>
                </div>

                {trialData.pubmed ? (
                  <div className="rounded-xl border border-teal-200 bg-teal-50/70 p-3.5">
                    <div className="flex items-center justify-between">
                      <span className="font-bold text-teal-900">NCBI PubMed Verified · PMID {trialData.pubmed.pmid}</span>
                      <a href={trialData.pubmed.url} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 font-semibold text-teal-800 underline">
                        Open <ExternalLink className="h-3 w-3" />
                      </a>
                    </div>
                    <p className="mt-1 font-medium text-stone-900">{trialData.pubmed.title}</p>
                    <p className="mt-1 text-[11px] text-stone-600">
                      {trialData.pubmed.journal} · {trialData.pubmed.pubdate} {trialData.pubmed.doi ? `· DOI ${trialData.pubmed.doi}` : ""}
                    </p>
                  </div>
                ) : (
                  <div className="rounded-xl border border-amber-200 bg-amber-50 p-3 text-amber-900">
                    No PubMed publication indexed yet — suitable for a <strong>PROSPECTIVE_BOUNTY</strong> baseline lock!
                  </div>
                )}
              </div>
            )}
          </div>

          <div className="rounded-2xl border border-teal-200 bg-white p-5 shadow-sm lg:col-span-5">
            <h2 className="text-base font-bold text-stone-900">Open-Results Tranche Simulator</h2>
            <p className="text-xs text-stone-500">
              Preview dual-tranche escrow payouts across ClinicalTrials.gov results posting and PubMed peer-review indexing.
            </p>
            <div className="mt-4 space-y-3 text-xs">
              <div className="grid grid-cols-2 gap-2">
                <label>
                  <span className="text-stone-600">Total Grant Pool (GEN)</span>
                  <input
                    type="number"
                    step="0.1"
                    value={simPoolGen}
                    onChange={(e) => setSimPoolGen(Math.max(0.1, Number(e.target.value)))}
                    className="mt-1 w-full rounded-lg border border-stone-300 px-2.5 py-1.5"
                  />
                </label>
                <label>
                  <span className="text-stone-600">Results Tranche ({simTranchePct}%)</span>
                  <input
                    type="range"
                    min={20}
                    max={100}
                    step={10}
                    value={simTranchePct}
                    onChange={(e) => setSimTranchePct(Number(e.target.value))}
                    className="mt-2.5 w-full accent-emerald-600"
                  />
                </label>
              </div>
              <div className="flex flex-wrap gap-3">
                <label className="inline-flex items-center gap-1.5 font-medium text-stone-700">
                  <input type="checkbox" checked={simCtOk} onChange={(e) => setSimCtOk(e.target.checked)} className="accent-emerald-600" />
                  CT.gov Results Posted
                </label>
                <label className="inline-flex items-center gap-1.5 font-medium text-stone-700">
                  <input type="checkbox" checked={simPmOk} onChange={(e) => setSimPmOk(e.target.checked)} className="accent-teal-600" />
                  PubMed Indexed
                </label>
              </div>
              <div className="rounded-xl border border-stone-200 bg-stone-50 p-3.5 space-y-2 mono-num">
                <div className="flex justify-between">
                  <span className="font-semibold text-stone-600">Settlement Status</span>
                  <span className="rounded-full bg-emerald-100 px-2 py-0.5 text-[11px] font-bold text-emerald-900">
                    {simOutcome.status}
                  </span>
                </div>
                <div className="grid grid-cols-2 gap-2 pt-1">
                  <div className="rounded-lg bg-white p-2.5 ring-1 ring-stone-200">
                    <div className="text-[10px] text-emerald-700">Investigator Payout</div>
                    <div className="font-bold text-stone-900">{simOutcome.investigator.toFixed(4)} GEN</div>
                  </div>
                  <div className="rounded-lg bg-white p-2.5 ring-1 ring-stone-200">
                    <div className="text-[10px] text-amber-700">Sponsor Refund</div>
                    <div className="font-bold text-stone-900">{simOutcome.refund.toFixed(4)} GEN</div>
                  </div>
                </div>
                <p className="text-[11px] text-stone-500">{simOutcome.note}</p>
              </div>
            </div>
          </div>
        </section>

        {/* On-Chain Forms */}
        <section className="grid gap-6 lg:grid-cols-2">
          <div className="rounded-2xl border border-stone-200 bg-white p-5 shadow-sm">
            <div className="flex items-center justify-between gap-2">
              <h2 className="text-base font-bold text-stone-900">1. Register Trial Milestone</h2>
              <div className="flex gap-1.5">
                <button
                  onClick={() => {
                    setMNct("NCT04368728");
                    setMMode("RETRO_VERIFICATION");
                    setMDeadline("2027-01-01T00:00:00Z");
                    setMReqPm(true);
                    setMPmid("33301246");
                    setMLabel("BNT162b2 Retro Verification");
                  }}
                  className="rounded-lg bg-emerald-50 px-2 py-1 text-[11px] font-semibold text-emerald-800 hover:bg-emerald-100"
                >
                  Retro Preset
                </button>
                <button
                  onClick={() => {
                    setMNct("NCT07769606");
                    setMMode("PROSPECTIVE_BOUNTY");
                    setMDeadline("2027-12-31T23:59:59Z");
                    setMReqPm(false);
                    setMPmid("");
                    setMLabel("Biobank Prospective Bounty");
                  }}
                  className="rounded-lg bg-amber-50 px-2 py-1 text-[11px] font-semibold text-amber-800 hover:bg-amber-100"
                >
                  Prospective Preset
                </button>
              </div>
            </div>
            <div className="mt-3 grid grid-cols-2 gap-3 text-xs">
              <label>
                <span className="text-stone-600">NCT ID</span>
                <input value={mNct} onChange={(e) => setMNct(e.target.value.toUpperCase())} className="mt-1 w-full rounded-lg border border-stone-300 px-3 py-1.5 font-mono" />
              </label>
              <label>
                <span className="text-stone-600">Mode</span>
                <select value={mMode} onChange={(e) => setMMode(e.target.value as "RETRO_VERIFICATION" | "PROSPECTIVE_BOUNTY")} className="mt-1 w-full rounded-lg border border-stone-300 px-3 py-1.5">
                  <option value="PROSPECTIVE_BOUNTY">PROSPECTIVE_BOUNTY</option>
                  <option value="RETRO_VERIFICATION">RETRO_VERIFICATION</option>
                </select>
              </label>
              <label>
                <span className="text-stone-600">Deadline (UTC ISO)</span>
                <input value={mDeadline} onChange={(e) => setMDeadline(e.target.value)} className="mt-1 w-full rounded-lg border border-stone-300 px-3 py-1.5 font-mono" />
              </label>
              <label>
                <span className="text-stone-600">Expected PMID (optional)</span>
                <input value={mPmid} onChange={(e) => setMPmid(e.target.value)} className="mt-1 w-full rounded-lg border border-stone-300 px-3 py-1.5 font-mono" />
              </label>
              <label className="col-span-2">
                <span className="text-stone-600">Milestone Label</span>
                <input value={mLabel} onChange={(e) => setMLabel(e.target.value)} className="mt-1 w-full rounded-lg border border-stone-300 px-3 py-1.5" />
              </label>
              <label className="col-span-2 inline-flex items-center gap-2 font-medium text-stone-700">
                <input type="checkbox" checked={mReqPm} onChange={(e) => setMReqPm(e.target.checked)} className="accent-emerald-600" />
                Require NCBI PubMed peer-reviewed verification
              </label>
            </div>
            <button
              onClick={() => runWrite(oracleAddr, "register_trial_milestone", [mNct, mMode, mDeadline, mReqPm, mPmid, mLabel], "Register Trial Milestone")}
              className="mt-4 w-full rounded-xl bg-emerald-700 py-2 text-xs font-semibold text-white hover:bg-emerald-800"
            >
              Register on ClinicalTrialOracle
            </button>
          </div>

          <div className="rounded-2xl border border-stone-200 bg-white p-5 shadow-sm flex flex-col justify-between">
            <div>
              <h2 className="text-base font-bold text-stone-900">2. Create Crowdfunded Grant Escrow</h2>
              <p className="text-xs text-stone-500">
                Canonical <code className="text-emerald-800">Address</code> storage prevents mixed-case hex lockouts during beneficiary transfers.
              </p>
              <div className="mt-3 grid grid-cols-2 gap-3 text-xs">
                <label>
                  <span className="text-stone-600">Milestone ID</span>
                  <input value={gMsId} onChange={(e) => setGMsId(e.target.value)} className="mt-1 w-full rounded-lg border border-stone-300 px-3 py-1.5 font-mono" />
                </label>
                <label>
                  <span className="text-stone-600">Results Tranche (bps)</span>
                  <input value={gTrancheBps} onChange={(e) => setGTrancheBps(e.target.value)} className="mt-1 w-full rounded-lg border border-stone-300 px-3 py-1.5 font-mono" />
                </label>
                <label className="col-span-2">
                  <span className="text-stone-600">Beneficiary Address</span>
                  <input value={gBen} onChange={(e) => setGBen(e.target.value)} className="mt-1 w-full rounded-lg border border-stone-300 px-3 py-1.5 font-mono" />
                </label>
                <label>
                  <span className="text-stone-600">Quick-Pledge Amount (GEN)</span>
                  <input value={pledgeGen} onChange={(e) => setPledgeGen(e.target.value)} className="mt-1 w-full rounded-lg border border-stone-300 px-3 py-1.5 font-mono" />
                </label>
                <label>
                  <span className="text-stone-600">Transfer Target (optional)</span>
                  <input value={transferTarget} onChange={(e) => setTransferTarget(e.target.value)} className="mt-1 w-full rounded-lg border border-stone-300 px-3 py-1.5 font-mono" />
                </label>
              </div>
            </div>
            <button
              onClick={() => runWrite(vaultAddr, "create_grant", [gMsId, gBen, Number(gTrancheBps)], `Create Grant (${gMsId})`)}
              className="mt-4 w-full rounded-xl bg-teal-700 py-2 text-xs font-semibold text-white hover:bg-teal-800"
            >
              Create Grant on TrialEscrowVault
            </button>
          </div>
        </section>

        {/* Live Accounting Invariant */}
        <section className="rounded-2xl border border-emerald-200 bg-white p-5 shadow-sm">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h2 className="flex items-center gap-2 text-base font-bold text-stone-900">
              <ShieldCheck className="h-4 w-4 text-emerald-600" /> Live On-Chain Wei Conservation Invariant
            </h2>
            <span className={`rounded-full px-3 py-0.5 text-xs font-bold ${invariant?.invariant_balanced ? "bg-emerald-100 text-emerald-800" : "bg-stone-100 text-stone-600"}`}>
              {invariant ? (invariant.invariant_balanced ? "INVARIANT BALANCED (0 WEI DRIFT)" : "UNBALANCED") : "Loading..."}
            </span>
          </div>
          {invariant && (
            <div className="mt-3 grid grid-cols-2 gap-3 text-xs sm:grid-cols-4 mono-num">
              <div className="rounded-xl bg-stone-50 p-3"><div className="text-stone-500">Total Deposited</div><div className="mt-1 font-bold text-stone-900">{formatGen(invariant.total_deposited_wei)}</div></div>
              <div className="rounded-xl bg-stone-50 p-3"><div className="text-stone-500">Active Locked</div><div className="mt-1 font-bold text-teal-800">{formatGen(invariant.total_active_locked_wei)}</div></div>
              <div className="rounded-xl bg-stone-50 p-3"><div className="text-stone-500">Pending Withdrawable</div><div className="mt-1 font-bold text-amber-800">{formatGen(invariant.total_withdrawable_wei)}</div></div>
              <div className="rounded-xl bg-stone-50 p-3"><div className="text-stone-500">Total Withdrawn</div><div className="mt-1 font-bold text-emerald-800">{formatGen(invariant.total_withdrawn_wei)}</div></div>
            </div>
          )}
        </section>

        {/* Live Milestones & Grants */}
        <section className="grid gap-6 lg:grid-cols-2">
          <div className="rounded-2xl border border-stone-200 bg-white p-5 shadow-sm">
            <h2 className="text-base font-bold text-stone-900">On-Chain Trial Milestones ({milestones.length})</h2>
            <div className="mt-3 space-y-3">
              {milestones.map((m) => (
                <div key={m.milestone_id} className="rounded-xl border border-stone-200 bg-stone-50/80 p-3.5 text-xs">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="font-bold text-stone-900">{m.milestone_id} · {m.nct_id}</span>
                    <span className={`rounded-full px-2 py-0.5 text-[11px] font-bold ${
                      m.status === "VERIFIED_OPEN_RESULTS" ? "bg-emerald-100 text-emerald-800"
                        : m.status === "BASELINE_ACTIVE" ? "bg-teal-100 text-teal-800"
                        : m.status === "ALREADY_PUBLISHED_AT_BASELINE" ? "bg-rose-100 text-rose-800"
                        : "bg-amber-100 text-amber-800"
                    }`}>{m.status}</span>
                  </div>
                  <div className="mt-1 font-medium text-stone-700">{m.label} ({m.mode})</div>
                  {m.pubmed_verified && (
                    <div className="mt-1.5 rounded-lg bg-white p-2 text-[11px] text-teal-900 ring-1 ring-teal-200">
                      PubMed PMID <strong>{m.selected_pmid}</strong> · {m.pubmed_journal} ({m.pubmed_pubdate})
                    </div>
                  )}
                  <div className="mt-2.5 flex flex-wrap gap-2">
                    {m.mode === "PROSPECTIVE_BOUNTY" && m.status === "PENDING" && (
                      <button onClick={() => runWrite(oracleAddr, "capture_baseline", [m.milestone_id], `Capture Baseline ${m.milestone_id}`)} className="rounded-lg bg-amber-600 px-2.5 py-1 text-[11px] font-semibold text-white hover:bg-amber-700">
                        Capture Baseline
                      </button>
                    )}
                    {((m.mode === "PROSPECTIVE_BOUNTY" && m.status === "BASELINE_ACTIVE") || (m.mode === "RETRO_VERIFICATION" && m.status === "PENDING")) && (
                      <button onClick={() => runWrite(oracleAddr, "verify_milestone", [m.milestone_id], `Verify ${m.milestone_id}`)} className="rounded-lg bg-emerald-700 px-2.5 py-1 text-[11px] font-semibold text-white hover:bg-emerald-800">
                        Verify via CT.gov × PubMed
                      </button>
                    )}
                  </div>
                </div>
              ))}
            </div>
          </div>

          <div className="rounded-2xl border border-stone-200 bg-white p-5 shadow-sm">
            <h2 className="text-base font-bold text-stone-900">On-Chain Crowdfunded Grants ({grants.length})</h2>
            <div className="mt-3 space-y-3">
              {grants.map((g) => (
                <div key={g.grant_id} className="rounded-xl border border-stone-200 bg-stone-50/80 p-3.5 text-xs">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="font-bold text-stone-900">{g.grant_id} · {g.nct_id} ({g.milestone_id})</span>
                    <span className={`rounded-full px-2 py-0.5 text-[11px] font-bold ${
                      g.status === "PAID_FULL" ? "bg-emerald-100 text-emerald-800"
                        : g.status === "OPEN" ? "bg-teal-100 text-teal-800"
                        : "bg-amber-100 text-amber-800"
                    }`}>{g.status}</span>
                  </div>
                  <div className="mt-1 space-y-0.5 text-stone-600 mono-num">
                    <div>Pool: <strong className="text-stone-900">{formatGen(g.total_pledged_wei)}</strong> ({g.funder_count} funder{g.funder_count === 1 ? "" : "s"})</div>
                    <div>Beneficiary: <span className="font-mono">{shortAddr(g.beneficiary)}</span> · Paid: {formatGen(g.beneficiary_payout_wei)}</div>
                  </div>
                  <div className="mt-2.5 flex flex-wrap gap-2">
                    {g.status === "OPEN" && (
                      <>
                        <button
                          onClick={() => {
                            try {
                              runWrite(vaultAddr, "pledge_grant", [g.grant_id], `Pledge ${pledgeGen} GEN to ${g.grant_id}`, parseGenToWei(pledgeGen));
                            } catch (e) {
                              setTxState({ stage: "error", action: "Pledge Grant", message: formatError(e) });
                            }
                          }}
                          className="rounded-lg bg-teal-700 px-2.5 py-1 text-[11px] font-semibold text-white hover:bg-teal-800"
                        >
                          + Pledge {pledgeGen} GEN
                        </button>
                        <button onClick={() => runWrite(vaultAddr, "transfer_beneficiary", [g.grant_id, transferTarget], `Transfer ${g.grant_id}`)} className="rounded-lg border border-stone-300 bg-white px-2.5 py-1 text-[11px] font-semibold text-stone-700 hover:bg-stone-100">
                          Transfer Ben
                        </button>
                        <button onClick={() => runWrite(vaultAddr, "settle_grant", [g.grant_id], `Settle ${g.grant_id}`)} className="rounded-lg bg-emerald-700 px-2.5 py-1 text-[11px] font-semibold text-white hover:bg-emerald-800">
                          Settle Grant
                        </button>
                      </>
                    )}
                    {(g.status === "REFUNDABLE" || g.status === "PAID_PARTIAL_REFUNDABLE") && (
                      <button onClick={() => runWrite(vaultAddr, "claim_refund", [g.grant_id], `Claim Refund ${g.grant_id}`)} className="rounded-lg bg-amber-600 px-2.5 py-1 text-[11px] font-semibold text-white hover:bg-amber-700">
                        Claim Refund
                      </button>
                    )}
                  </div>
                </div>
              ))}
            </div>
          </div>
        </section>

        <footer className="rounded-2xl border border-stone-200 bg-white/80 p-4 text-xs text-stone-600">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex flex-wrap items-center gap-2">
              <span className="font-semibold text-stone-800">Custom Deployment Override:</span>
              <input value={oracleAddr} onChange={(e) => setOracleAddr(e.target.value)} className="w-64 rounded-lg border border-stone-300 px-2 py-1 font-mono text-[11px]" />
              <input value={vaultAddr} onChange={(e) => setVaultAddr(e.target.value)} className="w-64 rounded-lg border border-stone-300 px-2 py-1 font-mono text-[11px]" />
            </div>
            <a href="https://github.com/wallechj/trialopenfund-genlayer" target="_blank" rel="noreferrer" className="font-semibold text-emerald-700 hover:underline">
              GitHub Repository →
            </a>
          </div>
        </footer>
      </main>
    </div>
  );
}
