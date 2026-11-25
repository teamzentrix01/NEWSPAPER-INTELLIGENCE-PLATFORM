"use client";
import { useState } from "react";
import Link from "next/link";
import { api } from "../lib/api";
import { all, useRead, useSession, useExport } from "../lib/platform";
export default function Ads({ initialTab }) {
  const { user } = useSession(),
    [tab, setTab] = useState(initialTab),
    [q, search] = useState(""),
    [type, setType] = useState(""),
    [city, setCity] = useState(""),
    [sort, order] = useState("confidence"),
    [selected, pick] = useState("");
  const [data, err] = useRead(async () => {
    const [ads, companies] = await Promise.all([
      all("advertisements"),
      all("companies"),
    ]);
    return { ads, companies };
  }, []);
  const [profile, profileError] = useRead(
    () => api("companies/" + selected),
    [selected],
    !!selected,
  );
  const [exportPaper, msg, busy] = useExport();
  const companies = data?.companies || [],
    ads = data?.ads || [],
    index = new Map(companies.map((c) => [c.id, c]));
  const matches = (v) => (v || "").toLowerCase().includes(q.toLowerCase());
  const filtered = ads
    .filter(
      (a) =>
        (!type || a.ad_type === type) &&
        (!city || city === index.get(a.company_id)?.city) &&
        (matches(a.advertiser) || matches(a.headline)),
    )
    .sort((a, b) =>
      sort === "confidence"
        ? (b.confidence || 0) - (a.confidence || 0)
        : (a.headline || "").localeCompare(b.headline || ""),
    );
  const companyList = companies.filter(
    (c) => matches(c.name) && (!city || city === c.city),
  );
  const exportIds =
    tab === "ads"
      ? filtered.map((a) => a.paper_id)
      : ads
          .filter((a) => companyList.some((c) => c.id === a.company_id))
          .map((a) => a.paper_id);
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold">Ad and company intelligence</h1>
          <p className="mu text-sm">
            Filter ads, open company profiles with ad history
          </p>
        </div>
        <button
          className="btn pri"
          disabled={!exportIds.length || busy || user?.role === "viewer"}
          title="Export workbooks for the matching newspapers"
          onClick={() => exportPaper(exportIds)}
        >
          Export Excel
        </button>
      </div>
      <div className="flex gap-2">
        {["ads", "companies"].map((t) => (
          <button
            key={t}
            className={"btn " + (tab === t ? "pri" : "sec")}
            onClick={() => {
              setTab(t);
              pick("");
            }}
          >
            {t === "ads" ? "Advertisements" : "Companies"}
          </button>
        ))}
      </div>
      <div className="card p-4 space-y-4">
        <div className="flex flex-wrap gap-2">
          <input
            className="inp max-w-xs"
            placeholder="Search company or headline"
            aria-label="Search"
            value={q}
            onChange={(e) => search(e.target.value)}
          />
          {tab === "ads" && (
            <select
              className="inp max-w-44"
              aria-label="Ad type"
              value={type}
              onChange={(e) => setType(e.target.value)}
            >
              <option value="">All ad types</option>
              {[...new Set(ads.map((a) => a.ad_type).filter(Boolean))].map(
                (t) => (
                  <option key={t}>{t}</option>
                ),
              )}
            </select>
          )}
          <select
            className="inp max-w-40"
            aria-label="City"
            value={city}
            onChange={(e) => setCity(e.target.value)}
          >
            <option value="">All cities</option>
            {[...new Set(companies.map((c) => c.city).filter(Boolean))].map(
              (c) => (
                <option key={c}>{c}</option>
              ),
            )}
          </select>
          {tab === "ads" && (
            <select
              aria-label="Sort by"
              className="inp max-w-44"
              value={sort}
              onChange={(e) => order(e.target.value)}
            >
              <option value="confidence">Confidence</option>
              <option value="headline">Headline</option>
            </select>
          )}
        </div>
        <div className="scroll-x">
          <table className="w-full min-w-[520px] text-sm text-left">
            <thead className="mu">
              <tr>
                {(tab === "ads"
                  ? [
                      "Company",
                      "Type",
                      "Placement",
                      "Size",
                      "Confidence",
                      "Source",
                    ]
                  : ["Company", "City", "Industry", "Ads"]
                ).map((t) => (
                  <th key={t} className="py-2">
                    {t}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {tab === "ads"
                ? filtered.map((a) => (
                    <tr className="border-t bd" key={a.id}>
                      <td className="py-2">
                        {a.company_id ? (
                          <button
                            className="font-medium"
                            onClick={() => pick(a.company_id)}
                          >
                            {a.advertiser || index.get(a.company_id)?.name}
                          </button>
                        ) : (
                          a.advertiser || "Unknown"
                        )}
                      </td>
                      <td>{a.ad_type || "—"}</td>
                      <td>{a.placement || "—"}</td>
                      <td>
                        {a.width != null
                          ? Math.round(a.width) +
                            " × " +
                            Math.round(a.height) +
                            " " +
                            a.unit
                          : "—"}
                      </td>
                      <td>
                        {a.confidence == null
                          ? "—"
                          : Math.round(a.confidence * 100) + "%"}
                      </td>
                      <td>
                        <Link
                          href={
                            "/viewer?paper=" + a.paper_id + "&page=" + a.page_id
                          }
                        >
                          View page
                        </Link>
                      </td>
                    </tr>
                  ))
                : companyList.map((c) => (
                    <tr key={c.id} className="border-t bd">
                      <td className="py-2">
                        <button onClick={() => pick(c.id)}>{c.name}</button>
                      </td>
                      <td>{c.city || "—"}</td>
                      <td>{c.industry || "—"}</td>
                      <td>{ads.filter((a) => a.company_id === c.id).length}</td>
                    </tr>
                  ))}
            </tbody>
          </table>
        </div>
        {!(tab === "ads" ? filtered : companyList).length && (
          <p className="empty">
            {user ? "No matching records." : "Log in to view records."}
          </p>
        )}
        {(err || msg) && <p role="status">{err || msg}</p>}
      </div>
      {selected && (
        <section className="card p-4 space-y-3">
          <div className="flex justify-between">
            <h2 className="font-semibold">
              {profile?.name || "Company profile"}
            </h2>
            <button className="btn sec" onClick={() => pick("")}>
              Close
            </button>
          </div>
          {profileError && <p role="alert">{profileError}</p>}
          {profile && (
            <>
              <p className="mu text-sm">
                {[profile.industry, profile.city, profile.website]
                  .filter(Boolean)
                  .join(" · ")}
              </p>
              {profile.contacts.map((c) => (
                <p key={c.id}>
                  {c.kind}: {c.value}
                </p>
              ))}
              <h3 className="font-semibold">Ad history</h3>
              {profile.advertisements.map((a) => (
                <Link
                  className="block text-sm"
                  key={a.id}
                  href={"/viewer?paper=" + a.paper_id + "&page=" + a.page_id}
                >
                  {a.headline || a.advertiser}
                </Link>
              ))}
            </>
          )}
        </section>
      )}
    </div>
  );
}
