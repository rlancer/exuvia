import { useState } from "react";
import { rows, useTable } from "exuvia";
import { Search } from "./Search";
import { Themes } from "./Themes";
import "./styles.css";

export interface Filing {
  ticker: string;
  company: string;
  sector: string;
  filed_date: string;
  year: number;
  accession: string;
}

export default function App() {
  const [tab, setTab] = useState<"themes" | "search">("themes");
  // Opened once, it stays, so going back finds the search as it was.
  const [searched, setSearched] = useState(false);
  const list = useTable("filing_list");
  const filings = rows<Filing>(list.data);
  const companies = new Set(filings.map((f) => f.ticker)).size;

  return (
    <main className="desk">
      <header>
        <div role="tablist" className="tabs">
          <button role="tab" aria-selected={tab === "themes"} onClick={() => setTab("themes")}>Themes</button>
          <button role="tab" aria-selected={tab === "search"} onClick={() => (setTab("search"), setSearched(true))}>Search</button>
        </div>
        {filings.length > 0 && (
          <p className="muted">
            {filings.length} annual reports from {companies} companies, the latest filed {filings[filings.length - 1].filed_date}
          </p>
        )}
      </header>
      {list.error && <p className="error">{list.error}</p>}
      <div hidden={tab !== "themes"}><Themes /></div>
      {searched && <div hidden={tab !== "search"}><Search filings={filings} /></div>}
    </main>
  );
}
