# TrialOpenFund

**DeSci Clinical Trial Open-Results Grant Escrow on GenLayer**

Live Web App: [https://trialopenfund-genlayer.vercel.app/](https://trialopenfund-genlayer.vercel.app/)

## Problem & Architecture

Clinical research sponsors and patient-advocacy DAOs routinely struggle to ensure completed clinical trials publicly post results and peer-reviewed findings. **TrialOpenFund** pairs crowdfunded native GEN grant escrows with dual-source NIH verification:

1. **`ClinicalTrialOracle`** (`contracts/clinical_trial_oracle.py`)
   - Queries **NIH ClinicalTrials.gov v2** compact fields API (`clinicaltrials.gov/api/v2/studies/{nct_id}?fields=...`) and cross-verifies peer-reviewed publications via **NCBI PubMed E-utilities** (`esummary.fcgi`) inside `gl.eq_principle.strict_eq`.
   - Supports two DeSci workflows:
     - **`RETRO_VERIFICATION`**: verifies completed studies that already posted results + PubMed indexing.
     - **`PROSPECTIVE_BOUNTY`**: locks a verified pre-results baseline (`hasResults == False`) strictly before deadline (`gl.message_raw["datetime"] < deadline_epoch`), sealing `ALREADY_PUBLISHED_AT_BASELINE` if a study already has results (preventing retroactive farming).
   - Fails closed to `ORACLE_UNAVAILABLE` on HTTP errors, malformed JSON, NCT mismatch, or missing PubMed records.

2. **`TrialEscrowVault`** (`contracts/trial_escrow_vault.py`)
   - Multi-funder crowdfunded clinical transparency grants supporting single-stage (`10000 bps`) or dual-tranche (`results_tranche_bps`, e.g. 60% results + 40% PubMed) settlement.
   - **Canonical `Address` Hygiene**: stores and compares `beneficiary` as canonical `Address` values so mixed-case hex spellings never lock grant transfer rights.
   - Automatic 100% per-funder refunds on `DEADLINE_MISSED`, `ORACLE_UNAVAILABLE`, or `ALREADY_PUBLISHED_AT_BASELINE`, plus pull-payment `_Wallet.emit_transfer` withdrawals with exact on-chain wei conservation (`total_deposited == total_withdrawn + total_withdrawable + total_active_locked`).

## Live GenLayer StudioNet Deployment (Chain ID 61999)

| Contract | Address | Studio Explorer |
|---|---|---|
| `ClinicalTrialOracle` | `0x1A8B143264c6F59597149f249f18562E25ABC9f0` | [View Contract](https://explorer-studio.genlayer.com/address/0x1A8B143264c6F59597149f249f18562E25ABC9f0) |
| `TrialEscrowVault` | `0x0613f82C561dD454Ef0237F2e471E7271544bBf8` | [View Contract](https://explorer-studio.genlayer.com/address/0x0613f82C561dD454Ef0237F2e471E7271544bBf8) |

### Verified StudioNet Transactions (`18/18 MAJORITY_AGREE`)
- Deploy `ClinicalTrialOracle`: `0x05a58a60b647a8db1e72b574f14d6b67b95e9f622474489fe39d7728975d5663`
- Deploy `TrialEscrowVault`: `0x724672407e3d4d445dae9f1493275068ee5ade639168e2cc5625a6d20ce69d31`
- Live Retroactive CT.gov × PubMed Verification (`TRIAL-0001` / `NCT04368728` → `VERIFIED_OPEN_RESULTS`, `PMID 33301246`, `N Engl J Med`), mixed-case `transfer_beneficiary`, `settle_grant` (`PAID_FULL`), & `withdraw()` (`0.60 GEN`):
  - Transfer (mixed-case hex): `0x304cdfaf70af9359b729e07b884c6848fe57f42f63df9fa5ee241c34dc83b612`
  - Verify live CT+PubMed: `0xee5fba55b12322cc542af24cfb047fca1b392897de13dd0dc082259d81640804`
  - Settle: `0x79949822c1377e28db69689722ea022503b12f1b7dd501eb3e3d1cfee5740dda`
  - Withdraw: `0x88e539e94a609debdd28d493257c3ff0b182aa7d94731831f32d20e4e33aa2a2`
- Anti-Cheat Baseline Guard (`TRIAL-0002` / `NCT04368728` as prospective → `ALREADY_PUBLISHED_AT_BASELINE`): `0xe43a85b257fcf3e6e293ad8973864e39be31018a027a8020633b90e2933e4929`
- Active Prospective Bounty (`TRIAL-0003` / `NCT07769606` → `BASELINE_ACTIVE`, `GRT-0002`: `0.50 + 0.30 = 0.80 GEN` locked, `invariant_balanced: true` across `1.40 GEN` deposited):
  - Baseline: `0x92a0496893aa4bf551ea2f60c7a9195f7a088ccf5b37eb9860f3095cb46fd796`
  - Sponsor pledge: `0xf3868c8cd53ae943716c1ca937446d925e59966b811057905a7cc1e4182199fb`
  - DAO pledge: `0x1c3c23593555e738b617f2ea99924dec59da4630f45d04f08c6f880a90c7aa06`

## Local Development & Testing

```bash
# Run deterministic Python unit test suite (retro CT+PubMed payout, baseline anti-cheat, deadline-miss refund, PubMed fault refund, mixed-case hex transfer)
python3 tests/test_trial_open_fund.py

# Run Next.js 15 frontend locally
npm install
npm run dev
```

## License

MIT
