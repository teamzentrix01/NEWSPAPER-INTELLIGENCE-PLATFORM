"use client";
import React, { useState } from "react";
import { useRouter } from "next/navigation";
import { api } from "../lib/api";
import { all, names, useRead, useSession, useExport } from "../lib/platform";
const stBadge = {
  completed: "bg-emerald-100 text-emerald-700",
  processing: "bg-blue-100 text-blue-700",
  queued: "bg-blue-100 text-blue-700",
  failed: "bg-rose-100 text-rose-700",
};
export default function Dashboard() {
  const router = useRouter(),
    { user } = useSession(),
    [open, setOpen] = useState(null),
    [range, setRange] = useState("7D"),
    [revision, refresh] = useState(0);
  const [overview, e1] = useRead(
    () => api("overview?days=" + parseInt(range)),
    [range, revision],
  );
  const [details, e2] = useRead(async () => {
    const [recent, articles, finished] = await Promise.all([
      api("newspapers?limit=8"),
      all("news"),
      all("newspapers?status=completed"),
    ]);
    const rows = await Promise.all(
      recent.map(async (n) => {
        const c = await api("newspapers/" + n.id + "/categories");
        return {
          ...n,
          ed: n.edition || "—",
          date: n.publication_date || "—",
          pages: n.total_pages ?? "—",
          ads: c.advertisement,
        };
      }),
    );
    const totals = {};
    for (const a of articles)
      totals[a.category] = (totals[a.category] || 0) + 1;
    return { rows, totals, processed: finished.length };
  }, [revision]);
  const [exportPaper, exportMessage, exportBusy] = useExport();
  const NEWS = details?.rows || [],
    bars = overview?.activity || [],
    max = Math.max(1, ...bars.map((x) => x.advertisements)),
    problem = e1 || e2;
  const c = overview?.counts || {},
    total = (c.articles || 0) + (c.advertisements || 0);
  const mix = Object.entries(names).map(([k, name], i) => [
    name,
    !overview || !details
      ? null
      : Math.round(
          (100 *
            (k === "advertisement"
              ? c.advertisements
              : details.totals[k] || 0)) /
            (total || 1),
        ),
    [
      "bg-sky-500",
      "bg-amber-500",
      "bg-rose-500",
      "bg-violet-500",
      "bg-teal-500",
    ][i],
  ]);
  const stats = [
    { l: "Newspapers processed", v: details?.processed, to: "/history" },
    { l: "Ads detected", v: c.advertisements, to: "/ads" },
    { l: "Companies", v: c.companies, to: "/ads?tab=companies" },
    { l: "Needs review", v: c.reviews, to: "/viewer" },
  ];
  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold">Dashboard</h1>
          <p className="mu text-sm">
            Today: processing activity and recent intelligence
          </p>
        </div>
        <div className="flex gap-2">
          <button className="btn sec" onClick={() => refresh((n) => n + 1)}>
            Refresh
          </button>
          <button className="btn pri" onClick={() => router.push("/upload")}>
            + New upload
          </button>
        </div>
      </div>
      <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
        {stats.map((s) => (
          <button
            key={s.l}
            onClick={() => router.push(s.to)}
            className="card p-4 text-left hover:ring-2 hover:ring-indigo-400"
          >
            <div className="mu text-xs">{s.l}</div>
            <div className="text-2xl font-bold mt-1">{s.v ?? "—"}</div>
          </button>
        ))}
      </div>
      <div className="grid lg:grid-cols-3 gap-4">
        <div className="card p-4 lg:col-span-2">
          <div className="flex justify-between items-center mb-3">
            <h2 className="font-semibold">Ads detected per day</h2>
            <div className="flex gap-1">
              {["7D", "30D"].map((r) => (
                <button
                  key={r}
                  onClick={() => setRange(r)}
                  className={"btn " + (range === r ? "pri" : "sec")}
                >
                  {r}
                </button>
              ))}
            </div>
          </div>
          <div className="flex items-end gap-2 h-40">
            {!bars.some((p) => p.advertisements) && (
              <p className="empty m-auto">
                {user
                  ? "No ad activity in this period."
                  : "Log in to view activity."}
              </p>
            )}
            {bars.some((p) => p.advertisements) &&
              bars.map((point, i) => (
                <div
                  key={i}
                  title={point.date + " · " + point.advertisements + " ads"}
                  className="flex-1 rounded-t bg-indigo-500 hover:bg-indigo-400 cursor-pointer"
                  style={{ height: (100 * point.advertisements) / max + "%" }}
                />
              ))}
          </div>
        </div>
        <div className="card p-4">
          <h2 className="font-semibold mb-3">Category mix</h2>
          {mix.map(([n, p, c]) => (
            <div key={n} className="block w-full text-left mb-3">
              <div className="flex justify-between text-sm">
                <span>{n}</span>
                <span className="mu">{p == null ? "—" : p + "%"}</span>
              </div>
              <div className="h-2 rounded soft mt-1">
                <div
                  className={"h-2 rounded " + c}
                  style={{ width: (p ?? 0) + "%" }}
                />
              </div>
            </div>
          ))}
        </div>
      </div>
      <div className="card p-4">
        <h2 className="font-semibold mb-3">Recent newspapers</h2>
        {(problem || exportMessage) && (
          <p role="status">{problem || exportMessage}</p>
        )}
        <div className="scroll-x">
          <table className="w-full text-sm min-w-[560px]">
            <thead>
              <tr className="mu text-left">
                <th className="py-2">Newspaper</th>
                <th>Edition</th>
                <th>Date</th>
                <th>Pages</th>
                <th>Ads</th>
                <th>Status</th>
              </tr>
            </thead>
            <tbody>
              {!NEWS.length && (
                <tr>
                  <td colSpan={6} className="empty">
                    {user
                      ? "No recent newspapers."
                      : "Log in to view newspapers."}
                  </td>
                </tr>
              )}
              {NEWS.map((n) => (
                <React.Fragment key={n.id}>
                  <tr
                    onClick={() => setOpen(open === n.id ? null : n.id)}
                    className="border-t bd cursor-pointer hover:bg-indigo-500/10"
                  >
                    <td className="py-2 font-medium">
                      <button aria-expanded={open === n.id}>{n.name}</button>
                    </td>
                    <td>{n.ed}</td>
                    <td>{n.date}</td>
                    <td>{n.pages}</td>
                    <td>{n.ads}</td>
                    <td>
                      <span
                        className={
                          "px-2 py-0.5 rounded-full text-xs " +
                          stBadge[n.status]
                        }
                      >
                        {n.status}
                      </span>
                    </td>
                  </tr>
                  {open === n.id && (
                    <tr>
                      <td colSpan="6" className="soft p-3">
                        <div className="flex flex-wrap gap-2 items-center text-sm">
                          <span className="mu">ID {n.id}</span>
                          <button
                            className="btn sec"
                            onClick={() => router.push("/viewer?paper=" + n.id)}
                          >
                            Open page viewer
                          </button>
                          <button
                            disabled={exportBusy || user?.role === "viewer"}
                            className="btn pri"
                            onClick={() => exportPaper([n.id])}
                          >
                            Export Excel
                          </button>
                        </div>
                      </td>
                    </tr>
                  )}
                </React.Fragment>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}
