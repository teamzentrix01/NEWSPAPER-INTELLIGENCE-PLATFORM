"use client";
import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { api } from "../lib/api";
import { all, useRead } from "../lib/platform";
import "./viewer.css";

function dateLabel(date) {
  if (!date) return "—";
  return new Date(date).toLocaleDateString("en-GB", {
    day: "2-digit", month: "short", year: "numeric", timeZone: "UTC",
  }).replaceAll(" ", "-");
}
export default function Viewer({ initialPaper, initialPage }) {
  const [chosen, pick] = useState(initialPaper);
  const [pageId, num] = useState(initialPage);
  const [note, setNote] = useState("");
  const [showAds, setShowAds] = useState(true);
  const [selected, selectAd] = useState("");
  const dialog = useRef(null);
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
  const [sheet, overlayError] = useRead(
    () => api("pages/" + pg.id + "/viewer"), [pg?.id, revision], !!pg?.image_id,
  );
  const ads = pg && sheet?.page?.id === pg.id
    ? sheet.advertisements.filter((ad) => ad.status !== "deleted" && ad.bbox?.length === 4)
    : [];
  const activeAd = ads.find((ad) => ad.id === selected);
  const registerUrl = "/ads?paper=" + pid;
  const error = e1 || e2 || overlayError || note;
  return (
    <div className="paperViewer">
      <header className="flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-xl font-bold">Page viewer</h1>
        <select className="inp max-w-full sm:max-w-md" aria-label="Newspaper" value={pid || ""}
          onChange={(e) => { pick(e.target.value); num(""); setNote(""); }}>
          {papers?.map((p) => <option key={p.id} value={p.id}>
            {[p.name, p.edition, dateLabel(p.publication_date || p.created_at), p.id.slice(0,6)].filter(Boolean).join(" · ")}
          </option>)}
        </select>
      </header>
      {error && <p role="alert">{error}</p>}
      {pending && <p role="status">Processing this edition…</p>}
      {paper?.status === "cancelled" && <p role="status">Processing stopped when a newer upload started.</p>}
      {paper?.status === "failed" && <p role="alert">Processing failed. Check upload history.</p>}
      {!pg && !pending && !error && <p className="mu">{pages || papers?.length === 0 ? "No pages available." : "Loading pages…"}</p>}
      {pg && <div className="flex flex-wrap items-center gap-3">
        <label className="flex items-center gap-2 text-sm">
          <input type="checkbox" checked={showAds} onChange={(e) => setShowAds(e.target.checked)} />
          Show ad outlines ({ads.length})
        </label>
        {ads.length > 0 && showAds && <span className="mu text-sm">Select an orange number for ad details</span>}
        <Link className="btn sec ml-auto" href={registerUrl}>View ad register</Link>
      </div>}
      {pg && <div id="page-reader" className="paperReader">
        <nav aria-label="Newspaper pages" className="paperRail">
          {pages.map((p) => <button key={p.id} aria-current={pg.id === p.id ? "page" : undefined}
            onClick={() => { num(p.id); }}>
            {p.image_id && <img loading="lazy" alt="" src={"/api/assets/" + p.image_id} />}
            Page {p.number}
            {p.ad_count > 0 && <small className="block text-indigo-700">{p.ad_count} {p.ad_count === 1 ? "ad" : "ads"}</small>}
          </button>)}
        </nav>
        <section key={"preview-" + pg.id} className="paperCanvas">
          {pg.image_id ? <div className="pageWithAds"><img className="paperPage" draggable={false} src={"/api/assets/" + pg.image_id} alt={"Newspaper page " + pg.number}
            width={pg.width} height={pg.height} />
            {showAds && ads.map((ad, index) => {
              const [left, top, right, bottom] = ad.bbox;
              const serial = ad.register?.[0] ?? index + 1;
              const label = "Ad " + serial + " · " + (ad.advertiser || "View details");
              return <div key={ad.id} className="pageAdOutline" style={{
                left: left / pg.width * 100 + "%", top: top / pg.height * 100 + "%",
                width: (right-left) / pg.width * 100 + "%", height: (bottom-top) / pg.height * 100 + "%",
              }}>
                <button type="button" aria-label={label} title={label}
                  onClick={() => { selectAd(ad.id); dialog.current.showModal(); }}>
                  {serial}
                </button>
              </div>;
            })}
          </div> : <p className="mu">Page preview is being prepared.</p>}
        </section>
      </div>}
      <dialog className="adSummary" ref={dialog} aria-label="Advertisement details"
        onClose={() => selectAd("")}>
        <div className="flex items-center justify-between gap-2">
          <h2 className="font-bold">Advertisement {activeAd?.register?.[0]}</h2>
          <button className="btn sec" onClick={() => dialog.current.close()}>Close</button>
        </div>
        {activeAd?.crop_id && <img className="adSummaryCrop" src={"/api/assets/" + activeAd.crop_id} alt="Selected advertisement" />}
        <dl className="adDetails">
          {activeAd?.register?.map((value, i) =>
            <div key={sheet.columns[i]}><dt>{sheet.columns[i]}</dt><dd>{value ?? "Needs review"}</dd></div>
          )}
        </dl>
        <p className="mu text-sm py-3">Dimensions are estimated from the PDF unless a booking size is printed.</p>
        <Link className="btn pri" href={registerUrl}>View ad register</Link>
      </dialog>
    </div>
  );
}
