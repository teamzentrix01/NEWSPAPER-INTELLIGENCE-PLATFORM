"use client";
import { useEffect, useState } from "react";
import { api } from "../lib/api";
import { all, useRead } from "../lib/platform";
import "./viewer.css";

const headers = [
  "Sr. No.", "Publication", "Edition", "Issue Date", "Page", "Ad Size (W × H / Sq. cm)",
  "Ad Height", "Ad Width", "Area (sq. cm)", "Client Name", "Color or Black and White",
  "Primary Ad Category", "Sub Ad Category", "Notice / Ad Type", "Actual Ad Size",
];
const types = {
  display: "Display Ad", classified: "Classified Ad", recruitment: "Recruitment Notice",
  education: "Display Ad", real_estate: "Display Ad", retail: "Display Ad",
  public_notice: "Public Notice", tender: "Tender Notice", sale_notice: "Sale Notice",
  legal_notice: "Legal Notice", advertorial: "Advertorial", obituary: "Obituary",
};
function dateLabel(date) {
  if (!date) return "—";
  return new Date(date).toLocaleDateString("en-GB", {
    day: "2-digit", month: "short", year: "numeric", timeZone: "UTC",
  }).replaceAll(" ", "-");
}
function measurements(ad) {
  const w = Number(ad.width_cm ?? ad.width * 2.54 / 72);
  const h = Number(ad.height_cm ?? ad.height * 2.54 / 72);
  const area = Number(ad.area_sq_cm ?? w * h);
  if (!(w > 0 && h > 0)) return ["—", "—", "—", "—"];
  return [ad.ad_size_display || w.toFixed(1) + " × " + h.toFixed(1) + " / " + area.toFixed(1) + " sq. cm",
    h.toFixed(1), w.toFixed(1), area.toFixed(1)];
}
function clean(value) {
  return (value || "").normalize("NFC").replace(/[\u0000\u00ad\u200b\ufeff]/g, "").trim();
}

export default function Viewer({ initialPaper, initialPage }) {
  const [chosen, pick] = useState(initialPaper);
  const [pageId, num] = useState(initialPage);
  const [selected, sel] = useState("");
  const [note, setNote] = useState("");
  const [revision, reload] = useState(0);
  const [papers, e1] = useRead(() => all("newspapers"), [revision]),
    pid = chosen || papers?.[0]?.id;
  const [loadedPages, e2] = useRead(
    () => api("newspapers/" + pid + "/pages?compact=true"),
    [pid, revision],
    !!pid,
  );
  const pages = loadedPages?.filter((p) => p.paper_id === pid);
  const pg = pages?.find((p) => p.id === pageId) || pages?.[0],
    paper = papers?.find((x) => x.id === pid);
  const pending = ["queued", "processing"].includes(paper?.status);
  useEffect(() => {
    if (!pending) return;
    let active = true, timer;
    async function check() {
      try {
        const latest = await api("newspapers/" + pid);
        if (!active) return;
        if (!["queued", "processing"].includes(latest.status)) {
          reload((n) => n + 1);
          return;
        }
      } catch (error) {
        if (!active) return;
        if (error.status && error.status < 500) {
          setNote(error.message);
          return;
        }
      }
      timer = setTimeout(check, 4500);
    }
    timer = setTimeout(check, 4500);
    return () => { active = false; clearTimeout(timer); };
  }, [pid, pending]);
  const [sheet, e3] = useRead(
    () => api("pages/" + pg.id + "/viewer"), [pg?.id, revision], !!pg,
  );
  const ready = sheet?.page?.id === pg?.id && !!pg;
  const ads = ready ? [...sheet.advertisements].sort((a,b) =>
    (a.bbox?.[1] - b.bbox?.[1]) || (a.bbox?.[0] - b.bbox?.[0])) : [];
  const active = ads.find((ad) => ad.id === selected);
  const text = clean(active ? active.text || active.ocr_clean : ready ? sheet.page.text : "");
  const error = e1 || e2 || e3 || note;
  function choose(id) {
    sel(id === selected ? "" : id);
    document.getElementById("page-reader")?.scrollIntoView({ block: "nearest" });
  }
  return (
    <div className="paperViewer">
      <header className="flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-xl font-bold">Page viewer</h1>
        <select className="inp max-w-full sm:max-w-md" aria-label="Newspaper" value={pid || ""}
          onChange={(e) => { pick(e.target.value); num(""); sel(""); setNote(""); }}>
          {papers?.map((p) => <option key={p.id} value={p.id}>
            {[p.name, p.edition, dateLabel(p.publication_date || p.created_at), p.id.slice(0,6)].filter(Boolean).join(" · ")}
          </option>)}
        </select>
      </header>
      {error && <p role="alert">{error}</p>}
      {pending && <p role="status">Processing this edition…</p>}
      {paper?.status === "failed" && <p role="alert">Processing failed. Check upload history.</p>}
      {!pg && !pending && !error && <p className="mu">{pages || papers?.length === 0 ? "No pages available." : "Loading pages…"}</p>}
      {pg && <div id="page-reader" className="paperReader">
        <nav aria-label="Newspaper pages" className="paperRail">
          {pages.map((p) => <button key={p.id} aria-current={pg.id === p.id ? "page" : undefined}
            onClick={() => { num(p.id); sel(""); }}>
            {p.image_id && <img loading="lazy" alt="" src={"/api/assets/" + p.image_id} />}
            Page {p.number}
          </button>)}
        </nav>
        <section key={pg.id} className="paperCanvas">
          {pg.image_id && <div className="paperPrint">
            <img alt={"Page " + pg.number} src={"/api/assets/" + pg.image_id} />
            {pg.width > 0 && pg.height > 0 && ads.map((ad,i) => {
              if (ad.bbox?.length !== 4) return null;
              const [x,y,r,b] = ad.bbox;
              return <button key={ad.id} aria-label={"Advertisement " + (i+1)}
                aria-pressed={active?.id === ad.id} onClick={() => choose(ad.id)}
                style={{left: x*100/pg.width+"%", top:y*100/pg.height+"%",
                  width:(r-x)*100/pg.width+"%", height:(b-y)*100/pg.height+"%"}}>
                <span>{i+1}</span>
              </button>;
            })}
          </div>}
        </section>
        <aside key={pg.id + selected} className="card paperCopy">
          <div className="flex items-center justify-between gap-2 mb-3">
            <h2 className="font-semibold">{active ? "Advertisement " + (ads.indexOf(active)+1) : "Page " + pg.number + " text"}</h2>
            {active && <button className="text-indigo-600 text-sm" onClick={() => sel("")}>Page text</button>}
          </div>
          {active?.crop_id && <img className="w-full mb-4 rounded" alt="Selected advertisement" src={"/api/assets/" + active.crop_id} />}
          <div className="viewerText" dir="auto">{text || (ready ? "No readable text detected." : error ? "" : "Loading text…")}</div>
        </aside>
      </div>}
      {ready && ads.length > 0 && <section className="card overflow-hidden">
        <h2 className="font-semibold px-4 py-3">Advertisements · Page {pg.number} ({ads.length})</h2>
        <div className="adSheet" tabIndex={0}>
          <table aria-label="Advertisements on this page">
            <thead><tr>{headers.map(h => <th scope="col" key={h}>{h}</th>)}</tr></thead>
            <tbody>{ads.map((ad,i) => {
              const cells = [i+1, paper?.name, paper?.edition, dateLabel(paper?.publication_date), pg.number,
                ...measurements(ad), clean(ad.advertiser || ad.advertiser_raw), ad.color_mode,
                ad.primary_category, ad.sub_category, types[ad.ad_type] || ad.ad_type?.replaceAll("_"," "), ad.actual_ad_size];
              return <tr key={ad.id} data-selected={active?.id === ad.id} onClick={() => choose(ad.id)}>
                {cells.map((cell,j) => <td key={headers[j]}>{j === 0
                  ? <button aria-label={"View ad " + cell}>{cell}</button> : cell || "—"}</td>)}
              </tr>;
            })}</tbody>
          </table>
        </div>
      </section>}
      {ready && !pending && !ads.length && <p className="mu text-sm">No advertisements detected on page {pg.number}.</p>}
    </div>
  );
}
