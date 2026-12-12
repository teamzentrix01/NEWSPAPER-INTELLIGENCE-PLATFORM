"use client";
import { useEffect, useState } from "react";
import { api } from "../lib/api";
import { all, names, useRead, useSession } from "../lib/platform";
const colors = {
  Ad: "#ca8a04",
  Other: "#64748b",
};
const type = (k) => (k === "advertisement" ? "Ad" : "Other");
const isNonAd = (k) => k !== "advertisement";
const ptToCm = (value) => Math.round((Number(value || 0) * 0.0352777778) * 10) / 10;
const display = (value) => value || "-";
export default function Viewer({ initialPaper, initialPage }) {
  const { user } = useSession(),
    [chosen, pick] = useState(initialPaper),
    [pageId, num] = useState(initialPage),
    [selected, sel] = useState(""),
    [filter, setFilter] = useState("Ad"),
    [version, refresh] = useState(0),
    [cat, setCat] = useState("regular_news"),
    [note, setNote] = useState(""),
    [reprocessing, setReprocessing] = useState(false),
    [busy, wait] = useState(false);
  const [papers, e1] = useRead(() => all("newspapers"), []),
    pid = chosen || papers?.[0]?.id;
  const [pages, e2] = useRead(
    () => api("newspapers/" + pid + "/pages"),
    [pid],
    !!pid,
  );
  const pg = pages?.find((p) => p.id === pageId) || pages?.[0],
    paper = papers?.find((x) => x.id === pid);
  const [sheet, e3] = useRead(
    () => api("pages/" + pg.id + "/blocks"),
    [pg?.id, version],
    !!pg,
  );
  // Ignore a previous page's response until useRead clears it.
  const pageSheet = sheet?.page?.id === pg?.id ? sheet : null;
  const pageMeta = pageSheet?.page || pg;
  const pageWidth = Number(pageMeta?.width);
  const pageHeight = Number(pageMeta?.height);
  const hasPageSize =
    Number.isFinite(pageWidth) &&
    pageWidth > 0 &&
    Number.isFinite(pageHeight) &&
    pageHeight > 0;
  const tasks = pageSheet?.review_tasks;
  const advertisements = pageSheet?.advertisements || [];
  const articles = pageSheet?.articles || [];
  const shown = (pageSheet?.blocks || []).filter((b) => {
    if (isNonAd(b.kind)) return false;
    if (filter === "Ad") return b.kind === "advertisement";
    if (filter === "All") return b.kind === "advertisement";
    return type(b.kind) === filter;
  });
  const b = shown.find((x) => x.id === selected) || shown[0],
    task = tasks
      ?.filter((t) => t.entity_type === "block" && t.entity_id === b?.id)
      .sort(
        (a, b) =>
          (b.status === "needs_review") - (a.status === "needs_review") ||
          b.created_at.localeCompare(a.created_at),
      )[0];
  useEffect(() => {
    setCat(names[b?.kind] ? b.kind : "regular_news");
    setNote("");
  }, [b?.id, b?.kind]);
  async function review(verify) {
    if (!b) return;
    wait(true);
    try {
      const pending = await api("workspace/blocks/" + b.id + "/review", {
        method: "POST",
      });
      if (verify) {
        const body =
          pending.reason === "Classification required"
            ? {
                finding: {
                  blocks: [0],
                  category: cat,
                  headline:
                    b.text?.split("\n")[0]?.slice(0, 180) || "Image region",
                  confidence: 1,
                },
              }
            : {};
        await api("review-tasks/" + pending.id, {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body),
        });
      }
      setNote(verify ? "Verified." : "Sent to review queue.");
      refresh((n) => n + 1);
    } catch (e) {
      setNote(e.message);
    } finally {
      wait(false);
    }
  }
  async function reprocessPaper() {
    if (!pid || reprocessing) return;
    setReprocessing(true);
    setNote("Starting fresh extraction with the updated classifier...");
    try {
      const result = await api("newspapers/" + pid + "/reprocess", { method: "POST" });
      pick(result.newspaper_id);
      num("");
      sel("");
      setNote("Fresh extraction started. The new edition is selected automatically.");
    } catch (e) {
      setNote(e.message);
    } finally {
      setReprocessing(false);
    }
  }
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold">Page viewer</h1>
          <p className="mu text-sm">
            {paper
              ? [paper.name, paper.edition, paper.publication_date]
                  .filter(Boolean)
                  .join(" · ")
              : "Inspect source pages and extracted blocks"}
          </p>
        </div>
        <div className="flex flex-wrap gap-1">
          {user?.role !== "viewer" && (
            <button className="btn sec" disabled={reprocessing} onClick={reprocessPaper}>
              {reprocessing ? "Starting..." : "Reprocess PDF"}
            </button>
          )}
          {[
            ["Ad", "Ads only"],
            ["All", "All regions"],
          ].map(([f, label]) => (
            <button
              className={"btn " + (filter === f ? "pri" : "sec")}
              key={f}
              onClick={() => setFilter(f)}
              title={
                f === "All"
                  ? "Debug: show every extracted region"
                  : f === "Ad"
                    ? "Highlight confirmed advertisements only"
                    : undefined
              }
            >
              {label}
            </button>
          ))}
        </div>
      </div>
      {!!papers?.length && (
        <select
          className="inp max-w-sm"
          aria-label="Newspaper"
          value={pid}
          onChange={(e) => {
            pick(e.target.value);
            num("");
            sel("");
          }}
        >
          {papers.map((p) => (
            <option key={p.id} value={p.id}>
              {p.name} ·{" "}
              {p.publication_date || p.created_at?.slice(0, 10) || "Undated"}
            </option>
          ))}
        </select>
      )}
      {(e1 || e2 || e3) && <p role="alert">{e1 || e2 || e3}</p>}
      <div className="grid min-w-0 lg:grid-cols-[110px_minmax(0,1fr)_320px] gap-4">
        <div className="flex lg:flex-col gap-2 overflow-auto">
          {pages?.map((p, i) => (
            <button
              className={
                "card shrink-0 w-20 lg:w-full h-24 overflow-hidden text-sm " +
                (pg?.id === p.id ? "ring-2 ring-indigo-500" : "")
              }
              key={p.id}
              onClick={() => {
                num(p.id);
                sel("");
              }}
            >
              {p.image_id && (
                <img
                  key={p.image_id}
                  loading="lazy"
                  alt=""
                  className="h-14 mx-auto"
                  src={"/api/assets/" + p.image_id}
                />
              )}
              Page {p.number}
            </button>
          ))}
        </div>
        <section className="card p-3 min-w-0 overflow-hidden">
          <div
            className="relative soft mx-auto rounded overflow-hidden"
            style={{
              aspectRatio:
                hasPageSize ? pageWidth + "/" + pageHeight : "3/4",
              maxWidth: 520,
              width: "100%",
              marginInline: "auto",
            }}
          >
            {pg?.image_id ? (
              <img
                key={pg.image_id + ":" + filter}
                alt={"Source page " + pg.number}
                className="w-full h-full"
                src={"/api/assets/" + pg.image_id}
              />
            ) : (
              <p className="empty text-center">
                {user
                  ? "No rendered page available."
                  : "Log in to view source pages."}
              </p>
            )}
            {hasPageSize &&
              shown.map((x) => {
                if (!Array.isArray(x.bbox) || x.bbox.length !== 4) return null;
                const [l, t, r, bt] = x.bbox;
                const isAd = x.kind === "advertisement";
                const c = colors[type(x.kind)];
                const debugAll = filter === "All";
                return (
                  <button
                    key={x.id}
                    aria-label={
                      "Select " +
                      type(x.kind) +
                      " block " +
                      (x.reading_order + 1)
                    }
                    title={
                      (isAd ? "Advertisement: " : "Region: ") +
                      (x.text?.slice(0, 100) || x.kind)
                    }
                    className="absolute rounded"
                    onClick={() => sel(x.id)}
                    style={{
                      left: (100 * l) / pageWidth + "%",
                      top: (100 * t) / pageHeight + "%",
                      width: (100 * (r - l)) / pageWidth + "%",
                      height: (100 * (bt - t)) / pageHeight + "%",
                      border:
                        (isAd ? "2px solid " : debugAll ? "1px dashed " : "2px solid ") +
                        c,
                      background: c + (b?.id === x.id ? "40" : isAd ? "18" : "0A"),
                      zIndex: isAd || b?.id === x.id ? 3 : 1,
                      pointerEvents: b?.id === x.id || isAd ? "auto" : "none",
                      opacity: !isAd && debugAll ? 0.55 : 1,
                    }}
                  />
                );
              })}
          </div>
          <div className="flex justify-center gap-3 mt-3 text-xs mu">
            <span>Showing confirmed advertisements only</span>
            <span>
              <i
                className="inline-block w-3 h-3 rounded mr-1"
                style={{ background: colors.Ad }}
              />
              Ad
            </span>
          </div>
          <div className="mt-4 border-t bd pt-3">
            <div className="text-xs font-semibold mb-2">
              {filter === "Ad" ? "Advertisements on this page" : "Blocks on this page"}
            </div>
            <div className="max-h-44 overflow-auto space-y-1">
              {!shown.length && (
                <p className="mu text-xs">
                  {filter === "Ad"
                    ? "No confirmed advertisements on this page."
                    : `No ${filter === "All" ? "extracted" : filter.toLowerCase()} blocks on this page.`}
                </p>
              )}
              {shown.map((x) => (
                <button
                  key={x.id}
                  className={
                    "w-full min-w-0 text-left rounded px-2 py-1 text-xs " +
                    (b?.id === x.id ? "bg-indigo-100 text-indigo-900" : "soft")
                  }
                  onClick={() => sel(x.id)}
                >
                  <span className="font-medium">
                    {type(x.kind)} · Block {x.reading_order + 1}
                  </span>
                  <span className="block truncate mu">
                    {x.text || "Image region"}
                  </span>
                </button>
              ))}
            </div>
          </div>
        </section>
        <section className="card p-4 space-y-3 h-fit">
          <h2 className="font-semibold">
            {b
              ? type(b.kind) + " · Block " + (b.reading_order + 1)
              : "Block details"}
          </h2>
          {b ? (
            <>
              <div className="mu text-xs">
                Page {pg.number} ·{" "}
                {task?.status?.replaceAll("_", " ") || "Extracted"}
              </div>
              <p className="viewerText soft rounded-lg p-3 text-sm whitespace-pre-wrap">
                {b.text || "Image region"}
              </p>
              <label className="text-xs mu">
                Category
                <select
                  className="inp mt-1"
                  disabled={
                    task?.reason !== "Classification required" ||
                    task.status === "verified" ||
                    user?.role === "viewer"
                  }
                  value={
                    task?.reason === "Classification required"
                      ? cat
                      : names[b.kind]
                        ? b.kind
                        : ""
                  }
                  onChange={(e) => setCat(e.target.value)}
                >
                  <option value="">Unclassified</option>
                  {Object.entries(names).map(([k, n]) => (
                    <option key={k} value={k}>
                      {n}
                    </option>
                  ))}
                </select>
              </label>
              <div className="flex justify-between text-xs mu">
                <span>Confidence</span>
                <span>
                  {b.confidence == null
                    ? "—"
                    : Math.round(b.confidence * 100) + "%"}
                </span>
              </div>
              <div className="h-2 rounded soft">
                <div
                  className="h-2 rounded bg-emerald-500"
                  style={{ width: 100 * (b.confidence || 0) + "%" }}
                />
              </div>
              {user?.role !== "viewer" && (
                <div className="flex gap-2">
                  <button
                    disabled={busy || task?.status === "verified"}
                    className="btn pri flex-1"
                    onClick={() => review(true)}
                  >
                    Verify
                  </button>
                  <button
                    disabled={busy || task?.status === "needs_review"}
                    className="btn sec flex-1"
                    onClick={() => review(false)}
                  >
                    Needs review
                  </button>
                </div>
              )}
            </>
          ) : (
            <p className="mu text-sm">
              Select a source block to inspect its text and confidence.
            </p>
          )}
          {note && <p role="status">{note}</p>}
        </section>
      </div>
      {(advertisements.length > 0 || articles.length > 0) && (
        <section className="card p-4 overflow-hidden">
          {advertisements.length > 0 && (
            <>
              <h2 className="font-semibold mb-3">Advertisement results</h2>
              <div className="overflow-x-auto">
                <table className="w-full min-w-[1100px] text-xs border-collapse">
                  <thead>
                    <tr className="bg-slate-800 text-white text-left">
                      <th className="p-2">Sr. No.</th>
                      <th className="p-2">Client Name</th>
                      <th className="p-2">Ad Size (W x H / Sq. cm)</th>
                      <th className="p-2">Height</th>
                      <th className="p-2">Width</th>
                      <th className="p-2">Area</th>
                      <th className="p-2">Color</th>
                      <th className="p-2">Primary Category</th>
                      <th className="p-2">Sub Category</th>
                      <th className="p-2">Notice / Ad Type</th>
                      <th className="p-2 bg-yellow-300 text-slate-900">Actual Ad Size</th>
                    </tr>
                  </thead>
                  <tbody>
                    {advertisements.map((ad, index) => {
                      const width =
                        ad.width_cm != null ? ad.width_cm : ptToCm(ad.width);
                      const height =
                        ad.height_cm != null ? ad.height_cm : ptToCm(ad.height);
                      const area =
                        ad.area_sq_cm != null
                          ? ad.area_sq_cm
                          : Math.round(width * height * 10) / 10;
                      return (
                        <tr key={ad.id} className="border-b bd align-top">
                          <td className="p-2">{index + 1}</td>
                          <td className="p-2 font-medium">
                            {display(ad.advertiser || ad.advertiser_raw)}
                          </td>
                          <td className="p-2">
                            {display(
                              ad.ad_size_display ||
                                `${width} × ${height} / ${area} sq. cm`,
                            )}
                          </td>
                          <td className="p-2">{height}</td>
                          <td className="p-2">{width}</td>
                          <td className="p-2">{area}</td>
                          <td className="p-2">
                            {display(ad.color_mode || ad.color)}
                          </td>
                          <td className="p-2">
                            {display(
                              ad.primary_category || ad.industry || ad.ad_type,
                            )}
                          </td>
                          <td className="p-2">
                            {display(
                              ad.sub_category ||
                                ad.product ||
                                ad.offer ||
                                ad.section,
                            )}
                          </td>
                          <td className="p-2">{display(ad.ad_type)}</td>
                          <td className="p-2 bg-yellow-100 font-semibold">
                            {display(
                              ad.actual_ad_size || `${width} × ${height}`,
                            )}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </>
          )}
          {articles.length > 0 && (
            <>
              <h2 className="font-semibold mt-5 mb-3">Article results</h2>
              <div className="overflow-x-auto">
                <table className="w-full min-w-[900px] text-xs border-collapse">
                  <thead>
                    <tr className="bg-slate-800 text-white text-left">
                      <th className="p-2">Sr. No.</th>
                      <th className="p-2">Headline</th>
                      <th className="p-2">Category</th>
                      <th className="p-2">Summary</th>
                      <th className="p-2">Language</th>
                      <th className="p-2">Confidence</th>
                    </tr>
                  </thead>
                  <tbody>
                    {articles.map((article, index) => (
                      <tr key={article.id} className="border-b bd align-top">
                        <td className="p-2">{index + 1}</td>
                        <td className="p-2 font-medium">{display(article.headline)}</td>
                        <td className="p-2">{display(article.category)}</td>
                        <td className="p-2 whitespace-pre-wrap">{display(article.summary)}</td>
                        <td className="p-2">{display(article.language)}</td>
                        <td className="p-2">{article.confidence == null ? "-" : Math.round(article.confidence * 100) + "%"}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </>
          )}
        </section>
      )}
    </div>
  );
}
