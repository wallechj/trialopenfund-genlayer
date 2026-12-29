import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "TrialOpenFund | DeSci Clinical Trial Transparency Grants on GenLayer",
  description:
    "Crowdfunded clinical trial open-results grants verified via NIH ClinicalTrials.gov v2 x NCBI PubMed consensus on GenLayer StudioNet.",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body className="antialiased selection:bg-emerald-200 selection:text-emerald-950">{children}</body>
    </html>
  );
}
