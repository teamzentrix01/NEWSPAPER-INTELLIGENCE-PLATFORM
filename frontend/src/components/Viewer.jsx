"use client";
import { useEffect, useState } from "react";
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
  const [edit, setEdit] = useState(null);
  const [saving, setSaving] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [dismissedAds, setDismissedAds] = useState(() => new Set());
  const [regions, setRegions] = useState([]);
  const [results, setResults] = useState([]);
  const [drawing, setDrawing] = useState(null);
  const [extracting, setExtracting] = useState(false);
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
  useEffect(() => {
    if (!pg?.id) return;
    try {
      const saved = JSON.parse(window.localStorage.getItem("manual-regions:" + pg.id) || "[]");
      if (Array.isArray(saved)) setRegions(saved);
    } catch { setRegions([]); }
  }, [pg?.id]);
  useEffect(() => {
    if (!pg?.id) return;
    window.localStorage.setItem("manual-regions:" + pg.id, JSON.stringify(regions));
  }, [pg?.id, regions]);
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
    ? sheet.advertisements.filter((ad) => ad.status !== "deleted" && !dismissedAds.has(ad.id))
    : [];
  const error = e1 || e2 || overlayError || note;
  function pagePoint(event, target = event.currentTarget) {
    const rect = target.getBoundingClientRect();
    return [
      Math.max(0, Math.min(pg.width, (event.clientX - rect.left) * pg.width / rect.width)),
      Math.max(0, Math.min(pg.height, (event.clientY - rect.top) * pg.height / rect.height)),
    ];
  }
  function beginRegion(event) {
    if (event.button !== 0 || !pg?.width) return;
    const start = pagePoint(event);
    const area = event.currentTarget;
    const move = (moveEvent) => {
      const end = pagePoint(moveEvent, area);
      setDrawing([Math.min(start[0], end[0]), Math.min(start[1], end[1]), Math.max(start[0], end[0]), Math.max(start[1], end[1])]);
    };
    const stop = (upEvent) => {
      const end = pagePoint(upEvent, area);
      const box = [Math.min(start[0], end[0]), Math.min(start[1], end[1]), Math.max(start[0], end[0]), Math.max(start[1], end[1])];
      if (box[2] - box[0] > 5 && box[3] - box[1] > 5) setRegions((items) => [...items, box]);
      setDrawing(null); window.removeEventListener("pointermove", move); window.removeEventListener("pointerup", stop);
    };
    window.addEventListener("pointermove", move); window.addEventListener("pointerup", stop, { once: true });
  }
  async function extractRegions() {
    if (!regions.length || extracting) return;
    setExtracting(true); setNote("");
    try {
      const response = await api("pages/" + pg.id + "/manual-extract", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ regions }) });
      setResults(response.results || []);
    } catch (err) { setNote(err.message); } finally { setExtracting(false); }
  }
  function startResize(event, ad, corner) {
    event.preventDefault();
    event.stopPropagation();
    const rect = event.currentTarget.closest(".pageWithAds").getBoundingClientRect();
    const base = ad.bbox.map(Number);
    const move = (ev) => {
      const dx = (ev.clientX - event.clientX) * pg.width / rect.width;
      const dy = (ev.clientY - event.clientY) * pg.height / rect.height;
      const next = base.slice();
      if (corner.includes("l")) next[0] = Math.max(0, Math.min(base[2] - 4, base[0] + dx));
      if (corner.includes("r")) next[2] = Math.min(pg.width, Math.max(base[0] + 4, base[2] + dx));
      if (corner.includes("t")) next[1] = Math.max(0, Math.min(base[3] - 4, base[1] + dy));
      if (corner.includes("b")) next[3] = Math.min(pg.height, Math.max(base[1] + 4, base[3] + dy));
      setEdit({ id: ad.id, bbox: next });
    };
    const stop = () => { window.removeEventListener("pointermove", move); window.removeEventListener("pointerup", stop); };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", stop, { once: true });
  }
  async function saveBox(ad) {
    if (!edit || edit.id !== ad.id) return;
    setSaving(true);
    try {
      await api("advertisements/" + ad.id, { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ bbox: edit.bbox }) });
      setEdit(null); reload((value) => value + 1);
    } catch (err) { setNote(err.message); } finally { setSaving(false); }
  }
  async function deleteBox(ad) {
    setDeleting(true);
    try {
      // PATCH remains compatible with a backend process that has not reloaded
      // the newer DELETE route yet.
      const response = await fetch("/api/advertisements/" + ad.id, {
        method: "DELETE", credentials: "same-origin",
      });
      if (response.status === 405) {
        await api("advertisements/" + ad.id, {
          method: "PATCH", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ status: "deleted" }),
        });
      } else if (!response.ok) {
        throw new Error("Could not delete this advertisement");
      }
      setEdit(null);
      setDismissedAds((current) => new Set([...current, ad.id]));
    } catch (err) { setNote(err.message); } finally { setDeleting(false); }
  }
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
      {paper?.status === "failed" && <p role="alert">Processing failed. Check upload history.</p>}
      {!pg && !pending && !error && <p className="mu">{pages || papers?.length === 0 ? "No pages available." : "Loading pages…"}</p>}
      {pg && <div id="page-reader" className="paperReader">
        <nav aria-label="Newspaper pages" className="paperRail">
          {pages.map((p) => <button key={p.id} aria-current={pg.id === p.id ? "page" : undefined}
            onClick={() => { num(p.id); }}>
            {p.image_id && <img loading="lazy" alt="" src={"/api/assets/" + p.image_id} />}
            Page {p.number}
          </button>)}
        </nav>
        <section key={"preview-" + pg.id} className="paperCanvas">
          {pg.image_id ? <div className="pageWithAds" onPointerDown={beginRegion}><img className="paperPage" src={"/api/assets/" + pg.image_id} alt={"Newspaper page " + pg.number}
            width={pg.width} height={pg.height} />
            {regions.concat(drawing ? [drawing] : []).map((box, i) => {
              const [left, top, right, bottom] = box;
              return <span key={i} className="manualRegion" aria-label={"Region " + (i + 1)}
                style={{ left: left / pg.width * 100 + "%", top: top / pg.height * 100 + "%",
                  width: (right-left) / pg.width * 100 + "%", height: (bottom-top) / pg.height * 100 + "%" }}>
                <span>{i + 1}</span>
              </span>;
            })}
          </div> : <p className="mu">Page preview is being prepared.</p>}
        </section>
      </div>}
      <div className="manualToolbar">
        <span>{regions.length} region{regions.length === 1 ? "" : "s"} selected</span>
        <div className="regionList">{regions.map((_, index) => <button type="button" key={index} className="regionChip" onClick={() => setRegions((items) => items.filter((__, itemIndex) => itemIndex !== index))}>Region {String(index + 1).padStart(2, "0")} ×</button>)}</div>
        <button className="btn sec" onClick={() => { setRegions([]); setResults([]); }} disabled={!regions.length}>Clear selections</button>
        <button className="btn pri" onClick={extractRegions} disabled={!regions.length || extracting}>{extracting ? "Extracting…" : "Extract Information"}</button>
      </div>
      {!!results.length && <section className="manualResults">
        {results.map((result) => <article className="card manualResult" key={result.region_id}>
          <h2>{result.region_id}</h2>
          {result.crop_id && <img className="manualCrop" src={"/api/assets/" + result.crop_id} alt={result.region_id + " source crop"} />}
          {result.elements?.length ? <div className="richElements">{result.elements.map((element) =>
            <div key={element.id} className={"richElement " + element.type} dir="auto">{element.text}</div>
          )}</div> : <p className="viewerText" dir="auto">{result.text || "No readable text found."}</p>}
          <small>OCR confidence {result.ocr_confidence == null ? "—" : Math.round(result.ocr_confidence * 100) + "%"}</small>
        </article>)}
      </section>}
    </div>
  );
}
