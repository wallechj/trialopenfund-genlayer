import { NextResponse } from "next/server";

const CT_FIELDS = "NCTId,BriefTitle,OverallStatus,HasResults,PrimaryCompletionDate,ResultsFirstPostDate,ReferencePMID,ReferenceType";

export async function GET(request: Request) {
  const { searchParams } = new URL(request.url);
  const nctId = (searchParams.get("nct") || "NCT04368728").trim().toUpperCase();
  if (!/^NCT\d{8}$/.test(nctId)) {
    return NextResponse.json({ ok: false, error: `Invalid NCT ID: ${nctId}` }, { status: 400 });
  }
  const ctUrl = `https://clinicaltrials.gov/api/v2/studies/${nctId}?fields=${CT_FIELDS}`;
  try {
    const ctRes = await fetch(ctUrl, { cache: "no-store" });
    if (!ctRes.ok) {
      return NextResponse.json({ ok: false, error: `ClinicalTrials.gov HTTP ${ctRes.status}` }, { status: 502 });
    }
    const ctJson = (await ctRes.json()) as {
      protocolSection?: {
        identificationModule?: { nctId?: string; briefTitle?: string };
        statusModule?: {
          overallStatus?: string;
          primaryCompletionDateStruct?: { date?: string };
          resultsFirstPostDateStruct?: { date?: string };
        };
        referencesModule?: { references?: Array<{ pmid?: string; type?: string }> };
      };
      hasResults?: boolean;
    };

    const ident = ctJson.protocolSection?.identificationModule ?? {};
    const statusMod = ctJson.protocolSection?.statusModule ?? {};
    const refs = ctJson.protocolSection?.referencesModule?.references ?? [];
    const resultsRefs = refs.filter((r) => r.pmid && (r.type === "RESULTS" || r.type === "DERIVED"));
    const preferredPmid = searchParams.get("pmid")?.trim() || resultsRefs[0]?.pmid || refs.find((r) => r.pmid)?.pmid || "";

    let pubmed: {
      pmid: string;
      title: string;
      journal: string;
      pubdate: string;
      doi: string;
      url: string;
    } | null = null;
    let pmUrl = "";

    if (preferredPmid && /^\d{1,10}$/.test(preferredPmid)) {
      pmUrl = `https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi?db=pubmed&id=${preferredPmid}&retmode=json`;
      const pmRes = await fetch(pmUrl, { cache: "no-store" });
      if (pmRes.ok) {
        const pmJson = (await pmRes.json()) as {
          result?: Record<string, { uid?: string; title?: string; source?: string; pubdate?: string; articleids?: Array<{ idtype?: string; value?: string }> }>;
        };
        const rec = pmJson.result?.[preferredPmid];
        if (rec && rec.uid === preferredPmid) {
          const doi = rec.articleids?.find((a) => a.idtype?.toLowerCase() === "doi")?.value ?? "";
          pubmed = {
            pmid: rec.uid,
            title: rec.title || "",
            journal: rec.source || "",
            pubdate: rec.pubdate || "",
            doi,
            url: `https://pubmed.ncbi.nlm.nih.gov/${rec.uid}/`,
          };
        }
      }
    }

    return NextResponse.json({
      ok: true,
      nctId: ident.nctId || nctId,
      briefTitle: ident.briefTitle || "",
      overallStatus: statusMod.overallStatus || "UNKNOWN",
      hasResults: Boolean(ctJson.hasResults),
      primaryCompletionDate: statusMod.primaryCompletionDateStruct?.date || "",
      resultsFirstPostDate: statusMod.resultsFirstPostDateStruct?.date || "",
      referenceCount: refs.length,
      resultsRefCount: resultsRefs.length,
      pubmed,
      sources: { clinicalTrialsUrl: ctUrl, pubmedUrl: pmUrl },
    });
  } catch (err) {
    return NextResponse.json(
      { ok: false, error: err instanceof Error ? err.message : "Failed to query NIH ClinicalTrials.gov" },
      { status: 500 }
    );
  }
}
