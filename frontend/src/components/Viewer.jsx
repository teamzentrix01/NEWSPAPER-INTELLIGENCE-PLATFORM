"use client";
import { useEffect, useState } from "react";
import { api } from "../lib/api";
import { all, names, useRead, useSession } from "../lib/platform";
const colors = {
  Article: "#2563eb",
  Ad: "#e11d48",
  Editorial: "#d97706",
  Other: "#64748b",
};
const type = (k) =>
  k === "advertisement"
    ? "Ad"
    : ["regular_news", "important_news", "text", "article"].includes(k)
      ? "Article"
      : ["editorial", "sponsored"].includes(k)
        ? "Editorial"
        : "Other";
export default function Viewer({ initialPaper, initialPage }) {
  const { user } = useSession(),
    [chosen, pick] = useState(initialPaper),
    [pageId, num] = useState(initialPage),
    [selected, sel] = useState(""),
    [filter, setFilter] = useState("All"),
    [version, refresh] = useState(0),
    [cat, setCat] = useState("regular_news"),
    [note, setNote] = useState(""),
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
  const [tasks, e4] = useRead(() => all("review-tasks"), [version]);
  // useRead clears asynchronously in its effect, so ignore the previous page's
  // response during the render before that effect runs.
  const pageSheet = sheet?.page?.id === pg?.id ? sheet : null;
  const pageMeta = pageSheet?.page || pg;
  const pageWidth = Number(pageMeta?.width);
  const pageHeight = Number(pageMeta?.height);
  const hasPageSize =
    Number.isFinite(pageWidth) && pageWidth > 0 &&
    Number.isFinite(pageHeight) && pageHeight > 0;
  const shown = (pageSheet?.blocks || []).filter(
    (b) => filter === "All" || type(b.kind) === filter,
  );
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
          {["All", "Article", "Ad", "Editorial"].map((f) => (
            <button
              className={"btn " + (filter === f ? "pri" : "sec")}
              key={f}
              onClick={() => setFilter(f)}
            >
              {f}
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
              {p.name} · {p.publication_date || p.created_at?.slice(0, 10) || "Undated"}
            </option>
          ))}
        </select>
      )}
      {(e1 || e2 || e3 || e4) && <p role="alert">{e1 || e2 || e3 || e4}</p>}
      <div className="grid lg:grid-cols-[110px_1fr_320px] gap-4">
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
        <section className="card p-3">
          <div
            className="relative soft mx-auto rounded overflow-hidden"
            style={{
              aspectRatio:
                hasPageSize ? pageWidth + "/" + pageHeight : "3/4",
              maxWidth: 520,
            }}
          >
            {pg?.image_id ? (
              <img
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
            {hasPageSize && shown.map((x) => {
              if (
                !Array.isArray(x.bbox) ||
                x.bbox.length !== 4 ||
                !x.bbox.every((value) => Number.isFinite(Number(value)))
              ) return null;
              const [l, t, r, bt] = x.bbox.map(Number);
              const c = colors[type(x.kind)];
              return (
                <button
                  key={x.id}
                  aria-label={
                    "Select " + type(x.kind) + " block " + (x.reading_order + 1)
                  }
                  title={x.text?.slice(0, 100) || x.kind}
                  className="absolute rounded"
                  onClick={() => sel(x.id)}
                  style={{
                    left: (100 * l) / pageWidth + "%",
                    top: (100 * t) / pageHeight + "%",
                    width: (100 * (r - l)) / pageWidth + "%",
                    height: (100 * (bt - t)) / pageHeight + "%",
                    border: "2px solid " + c,
                    background: c + (b?.id === x.id ? "40" : "14"),
                  }}
                />
              );
            })}
          </div>
          <div className="flex justify-center gap-3 mt-3 text-xs mu">
            {Object.entries(colors)
              .slice(0, 3)
              .map(([k, c]) => (
                <span key={k}>
                  <i
                    className="inline-block w-3 h-3 rounded mr-1"
                    style={{ background: c }}
                  />
                  {k}
                </span>
              ))}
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
    </div>
  );
}

