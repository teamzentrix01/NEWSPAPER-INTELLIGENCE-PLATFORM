"use client";
import { useMemo, useState } from "react";
import Link from "next/link";
import { api } from "../lib/api";
import { all, useRead, useSession, useExport } from "../lib/platform";

const emptyEdit = {
  advertiser: "",
  primary_category: "",
  sub_category: "",
  ad_type: "",
  color_mode: "",
  actual_ad_size: "",
  width_cm: "",
  height_cm: "",
  bbox: "",
  ocr_clean: "",
  text: "",
};

const NOTICE_LABELS = {
  display: "Display Ad",
  classified: "Classified Ad",
  recruitment: "Recruitment Notice",
  education: "Display Ad",
  real_estate: "Display Ad",
  retail: "Display Ad",
  public_notice: "Public Notice",
  tender: "Tender Notice",
  sale_notice: "Sale Notice",
  advertorial: "Advertorial",
  obituary: "Obituary",
  legal_notice: "Legal Notice",
  government_notification: "Government Notification",
  other: "Other",
};

const AD_COLUMNS = [
  "Sr. No.",
  "Publication",
  "Edition",
  "Issue Date",
  "Page",
  "Ad Size (W x H / Sq. cm)",
  "Ad Height",
  "Ad Width",
  "Area (sq. cm)",
  "Client Name",
  "Color or Black and White",
  "Primary Ad Category",
  "Sub Ad Category",
  "Notice / Ad Type",
  "Actual Ad Size",
];

function fmtDate(value) {
  if (!value) return "—";
  const d = new Date(value);
  if (Number.isNaN(d.getTime())) return String(value);
  return d.toLocaleDateString("en-GB", {
    day: "2-digit",
    month: "short",
    year: "numeric",
  });
}

function noticeLabel(adType) {
  if (!adType) return "—";
  return NOTICE_LABELS[adType] || String(adType).replaceAll("_", " ");
}

function adMetrics(a) {
  const width = a.width_cm != null ? a.width_cm : null;
  const height = a.height_cm != null ? a.height_cm : null;
  const area =
    a.area_sq_cm != null
      ? a.area_sq_cm
      : width != null && height != null
        ? Math.round(width * height * 10) / 10
        : null;
  const size =
    a.ad_size_display ||
    (width != null && height != null
      ? `${width} x ${height} / ${area} sq. cm`
      : "—");
  return { width, height, area, size };
}

export default function Ads({ initialTab }) {
  const { user } = useSession(),
    [tab, setTab] = useState(initialTab),
    [q, search] = useState(""),
    [type, setType] = useState(""),
    [primary, setPrimary] = useState(""),
    [sub, setSub] = useState(""),
    [color, setColor] = useState(""),
    [publication, setPublication] = useState(""),
    [edition, setEdition] = useState(""),
    [pageNo, setPageNo] = useState(""),
    [dateFrom, setDateFrom] = useState(""),
    [dateTo, setDateTo] = useState(""),
    [minArea, setMinArea] = useState(""),
    [minConfidence, setMinConfidence] = useState(""),
    [city, setCity] = useState(""),
    [sort, order] = useState("confidence"),
    [selectedCompany, pickCompany] = useState(""),
    [selectedAd, pickAd] = useState(""),
    [edit, setEdit] = useState(emptyEdit),
    [note, setNote] = useState(""),
    [busySave, setBusySave] = useState(false),
    [version, refresh] = useState(0);
  const [data, err] = useRead(async () => {
    const [ads, companies] = await Promise.all([
      all("advertisements"),
      all("companies"),
    ]);
    return { ads, companies };
  }, [version]);
  const [profile, profileError] = useRead(
    () => api("companies/" + selectedCompany),
    [selectedCompany, version],
    !!selectedCompany,
  );
  const [detail, detailError] = useRead(
    () => api("advertisements/" + selectedAd),
    [selectedAd, version],
    !!selectedAd,
  );
  const [exportPaper, msg, busy] = useExport();
  const companies = data?.companies || [],
    ads = data?.ads || [],
    index = new Map(companies.map((c) => [c.id, c]));
  const matches = (v) => (v || "").toLowerCase().includes(q.toLowerCase());
  const filtered = useMemo(() => {
    const needle = q.toLowerCase();
    const hit = (v) => (v || "").toLowerCase().includes(needle);
    const byId = new Map(companies.map((c) => [c.id, c]));
    return ads
      .filter((a) => a.status !== "deleted")
      .filter((a) => {
        const issue = a.issue_date ? String(a.issue_date).slice(0, 10) : "";
        return (
          (!type || a.ad_type === type) &&
          (!primary || a.primary_category === primary) &&
          (!sub || a.sub_category === sub) &&
          (!color || (a.color_mode || "") === color) &&
          (!publication || (a.publication || "") === publication) &&
          (!edition || (a.edition || "") === edition) &&
          (!pageNo || String(a.page_number) === pageNo) &&
          (!dateFrom || (issue && issue >= dateFrom)) &&
          (!dateTo || (issue && issue <= dateTo)) &&
          (!minArea || (a.area_sq_cm || 0) >= Number(minArea)) &&
          (!minConfidence || (a.confidence || 0) >= Number(minConfidence) / 100) &&
          (!city || city === byId.get(a.company_id)?.city) &&
          (hit(a.advertiser) ||
            hit(a.advertiser_raw) ||
            hit(a.headline) ||
            hit(a.publication) ||
            hit(a.primary_category))
        );
      })
      .sort((a, b) =>
        sort === "confidence"
          ? (b.confidence || 0) - (a.confidence || 0)
          : sort === "area"
            ? (b.area_sq_cm || 0) - (a.area_sq_cm || 0)
            : (a.advertiser || "").localeCompare(b.advertiser || ""),
      );
  }, [
    ads,
    companies,
    type,
    primary,
    sub,
    color,
    publication,
    edition,
    pageNo,
    dateFrom,
    dateTo,
    minArea,
    minConfidence,
    city,
    q,
    sort,
  ]);
  const companyList = companies.filter(
    (c) => matches(c.name) && (!city || city === c.city),
  );
  const exportIds =
    tab === "ads"
      ? filtered.map((a) => a.paper_id)
      : ads
          .filter((a) => companyList.some((c) => c.id === a.company_id))
          .map((a) => a.paper_id);

  function openAd(id) {
    pickAd(id);
    pickCompany("");
    setNote("");
  }

  function startEdit(record) {
    setEdit({
      advertiser: record.advertiser || "",
      primary_category: record.primary_category || "",
      sub_category: record.sub_category || "",
      ad_type: record.ad_type || "",
      color_mode: record.color_mode || record.color || "",
      actual_ad_size: record.actual_ad_size || "",
      width_cm: record.width_cm ?? "",
      height_cm: record.height_cm ?? "",
      bbox: Array.isArray(record.bbox) ? record.bbox.join(", ") : "",
      ocr_clean: record.ocr_clean || record.text || "",
      text: record.text || "",
    });
  }

  async function saveAd(e) {
    e.preventDefault();
    if (!selectedAd || user?.role === "viewer") return;
    setBusySave(true);
    setNote("");
    try {
      const body = {};
      for (const [key, value] of Object.entries(edit)) {
        if (value === "" || value == null) continue;
        if (key === "bbox") {
          const parts = String(value)
            .split(",")
            .map((v) => Number(v.trim()));
          if (parts.length === 4 && parts.every((n) => Number.isFinite(n)))
            body.bbox = parts;
          continue;
        }
        body[key] =
          key === "width_cm" || key === "height_cm" ? Number(value) : value;
      }
      await api("advertisements/" + selectedAd, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      setNote("Advertisement updated.");
      refresh((n) => n + 1);
    } catch (error) {
      setNote(error.message);
    } finally {
      setBusySave(false);
    }
  }

  const unique = (key) =>
    [...new Set(ads.map((a) => a[key]).filter(Boolean))].sort();

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold">Ad and company intelligence</h1>
          <p className="mu text-sm">
            Filter ads, correct extractions, and export Excel-ready registers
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
              pickCompany("");
              pickAd("");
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
            placeholder="Search client, publication, category"
            aria-label="Search"
            value={q}
            onChange={(e) => search(e.target.value)}
          />
          {tab === "ads" && (
            <>
              <select
                className="inp max-w-44"
                aria-label="Publication"
                value={publication}
                onChange={(e) => setPublication(e.target.value)}
              >
                <option value="">All publications</option>
                {unique("publication").map((v) => (
                  <option key={v}>{v}</option>
                ))}
              </select>
              <select
                className="inp max-w-36"
                aria-label="Edition"
                value={edition}
                onChange={(e) => setEdition(e.target.value)}
              >
                <option value="">All editions</option>
                {unique("edition").map((v) => (
                  <option key={v}>{v}</option>
                ))}
              </select>
              <input
                className="inp max-w-36"
                type="date"
                aria-label="Issue date from"
                value={dateFrom}
                onChange={(e) => setDateFrom(e.target.value)}
              />
              <input
                className="inp max-w-36"
                type="date"
                aria-label="Issue date to"
                value={dateTo}
                onChange={(e) => setDateTo(e.target.value)}
              />
              <input
                className="inp max-w-24"
                placeholder="Page"
                aria-label="Page"
                value={pageNo}
                onChange={(e) => setPageNo(e.target.value)}
              />
              <select
                className="inp max-w-44"
                aria-label="Primary category"
                value={primary}
                onChange={(e) => setPrimary(e.target.value)}
              >
                <option value="">All primary categories</option>
                {unique("primary_category").map((v) => (
                  <option key={v}>{v}</option>
                ))}
              </select>
              <select
                className="inp max-w-44"
                aria-label="Sub category"
                value={sub}
                onChange={(e) => setSub(e.target.value)}
              >
                <option value="">All sub categories</option>
                {unique("sub_category").map((v) => (
                  <option key={v}>{v}</option>
                ))}
              </select>
              <select
                className="inp max-w-44"
                aria-label="Ad type"
                value={type}
                onChange={(e) => setType(e.target.value)}
              >
                <option value="">All ad types</option>
                {unique("ad_type").map((v) => (
                  <option key={v}>{v}</option>
                ))}
              </select>
              <select
                className="inp max-w-40"
                aria-label="Color mode"
                value={color}
                onChange={(e) => setColor(e.target.value)}
              >
                <option value="">Color / B&W</option>
                <option>Color</option>
                <option>Black and White</option>
              </select>
              <input
                className="inp max-w-28"
                placeholder="Min area cm²"
                aria-label="Minimum area"
                value={minArea}
                onChange={(e) => setMinArea(e.target.value)}
              />
              <input
                className="inp max-w-28"
                placeholder="Min conf %"
                aria-label="Minimum confidence"
                value={minConfidence}
                onChange={(e) => setMinConfidence(e.target.value)}
              />
            </>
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
              <option value="area">Area</option>
              <option value="client">Client</option>
            </select>
          )}
        </div>
        <div className="scroll-x">
          <table className="w-full min-w-[1600px] text-xs text-left border-collapse">
            <thead>
              <tr className="bg-slate-800 text-white">
                {(tab === "ads" ? AD_COLUMNS : ["Company", "City", "Industry", "Ads"]).map(
                  (t) => (
                    <th
                      key={t}
                      className={
                        "py-2 px-2 font-semibold whitespace-nowrap " +
                        (t === "Actual Ad Size" ? "bg-yellow-300 text-slate-900" : "")
                      }
                    >
                      {t}
                    </th>
                  ),
                )}
              </tr>
            </thead>
            <tbody>
              {tab === "ads"
                ? filtered.map((a, i) => {
                    const { width, height, area, size } = adMetrics(a);
                    return (
                      <tr className="border-b bd align-top" key={a.id}>
                        <td className="py-2 px-2">{i + 1}</td>
                        <td className="px-2">{a.publication || "—"}</td>
                        <td className="px-2">{a.edition || "—"}</td>
                        <td className="px-2 whitespace-nowrap">
                          {fmtDate(a.issue_date)}
                        </td>
                        <td className="px-2">{a.page_number ?? "—"}</td>
                        <td className="px-2 whitespace-nowrap">{size}</td>
                        <td className="px-2">{height ?? "—"}</td>
                        <td className="px-2">{width ?? "—"}</td>
                        <td className="px-2">{area ?? "—"}</td>
                        <td className="px-2 font-medium">
                          <button
                            className="text-left"
                            onClick={() => {
                              openAd(a.id);
                              startEdit(a);
                            }}
                          >
                            {a.advertiser || a.advertiser_raw || "Needs review"}
                          </button>
                        </td>
                        <td className="px-2">{a.color_mode || "—"}</td>
                        <td className="px-2">{a.primary_category || "—"}</td>
                        <td className="px-2">{a.sub_category || "—"}</td>
                        <td className="px-2">{noticeLabel(a.ad_type)}</td>
                        <td className="px-2 bg-yellow-100 font-semibold whitespace-nowrap">
                          {a.actual_ad_size ||
                            (width != null && height != null
                              ? `${width} x ${height}`
                              : "—")}
                        </td>
                      </tr>
                    );
                  })
                : companyList.map((c) => (
                    <tr key={c.id} className="border-b bd">
                      <td className="py-2 px-2">
                        <button onClick={() => pickCompany(c.id)}>{c.name}</button>
                      </td>
                      <td className="px-2">{c.city || "—"}</td>
                      <td className="px-2">{c.industry || "—"}</td>
                      <td className="px-2">
                        {ads.filter((a) => a.company_id === c.id).length}
                      </td>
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
        {(err || msg || note) && <p role="status">{err || msg || note}</p>}
      </div>
      {selectedAd && (
        <section className="card p-4 space-y-3">
          <div className="flex justify-between gap-3">
            <h2 className="font-semibold">Advertisement detail</h2>
            <button className="btn sec" onClick={() => pickAd("")}>
              Close
            </button>
          </div>
          {detailError && <p role="alert">{detailError}</p>}
          {detail && (
            <div className="grid lg:grid-cols-[220px_minmax(0,1fr)] gap-4">
              <div className="space-y-2">
                {detail.crop_id && (
                  <img
                    alt="Advertisement crop"
                    className="w-full rounded soft"
                    src={"/api/assets/" + detail.crop_id}
                  />
                )}
                <Link
                  className="btn sec inline-flex"
                  href={
                    "/viewer?paper=" +
                    detail.paper_id +
                    "&page=" +
                    detail.page_id
                  }
                >
                  Open source page
                </Link>
              </div>
              <div className="space-y-3">
                <dl className="grid sm:grid-cols-2 gap-2 text-sm">
                  {[
                    ["Publication", detail.publication],
                    ["Edition", detail.edition],
                    ["Issue Date", fmtDate(detail.issue_date)],
                    ["Page", detail.page_number],
                    ["Client", detail.advertiser || detail.advertiser_raw],
                    ["Color", detail.color_mode || detail.color],
                    ["Primary", detail.primary_category],
                    ["Sub category", detail.sub_category],
                    ["Ad type", detail.ad_type],
                    ["Size", detail.ad_size_display],
                    ["Actual size", detail.actual_ad_size],
                    [
                      "Confidence",
                      detail.confidence == null
                        ? "—"
                        : Math.round(detail.confidence * 100) + "%",
                    ],
                    [
                      "OCR confidence",
                      detail.ocr_confidence == null
                        ? "—"
                        : Math.round(detail.ocr_confidence * 100) + "%",
                    ],
                  ].map(([k, v]) => (
                    <div key={k}>
                      <dt className="mu text-xs">{k}</dt>
                      <dd>{v || "—"}</dd>
                    </div>
                  ))}
                </dl>
                <div>
                  <div className="text-xs mu mb-1">Cleaned OCR text</div>
                  <p className="viewerText soft rounded p-3 text-sm whitespace-pre-wrap max-h-48 overflow-auto">
                    {detail.ocr_clean || detail.text || "No OCR text"}
                  </p>
                </div>
                <div>
                  <div className="text-xs mu mb-1">Raw OCR text</div>
                  <p className="viewerText soft rounded p-3 text-sm whitespace-pre-wrap max-h-40 overflow-auto opacity-90">
                    {detail.ocr_raw || "No raw OCR stored yet — reprocess to regenerate."}
                  </p>
                </div>
                {user?.role !== "viewer" && (
                  <form className="grid sm:grid-cols-2 gap-2" onSubmit={saveAd}>
                    {[
                      ["advertiser", "Client name"],
                      ["primary_category", "Primary category"],
                      ["sub_category", "Sub category"],
                      ["ad_type", "Ad type"],
                      ["actual_ad_size", "Actual ad size"],
                      ["width_cm", "Width cm"],
                      ["height_cm", "Height cm"],
                      ["bbox", "Bounding box x0,y0,x1,y1"],
                    ].map(([key, label]) => (
                      <label key={key} className="text-xs mu">
                        {label}
                        <input
                          className="inp mt-1"
                          value={edit[key]}
                          onChange={(e) =>
                            setEdit({ ...edit, [key]: e.target.value })
                          }
                        />
                      </label>
                    ))}
                    <label className="text-xs mu sm:col-span-2">
                      Cleaned / display text
                      <textarea
                        className="inp mt-1 viewerText min-h-28"
                        value={edit.ocr_clean}
                        onChange={(e) =>
                          setEdit({
                            ...edit,
                            ocr_clean: e.target.value,
                            text: e.target.value,
                          })
                        }
                      />
                    </label>
                    <label className="text-xs mu">
                      Color mode
                      <select
                        className="inp mt-1"
                        value={edit.color_mode}
                        onChange={(e) =>
                          setEdit({ ...edit, color_mode: e.target.value })
                        }
                      >
                        <option value="">Unchanged / blank</option>
                        <option>Color</option>
                        <option>Black and White</option>
                      </select>
                    </label>
                    <div className="sm:col-span-2">
                      <button className="btn pri" disabled={busySave}>
                        {busySave ? "Saving…" : "Save corrections"}
                      </button>
                    </div>
                  </form>
                )}
              </div>
            </div>
          )}
        </section>
      )}
      {selectedCompany && (
        <section className="card p-4 space-y-3">
          <div className="flex justify-between">
            <h2 className="font-semibold">
              {profile?.name || "Company profile"}
            </h2>
            <button className="btn sec" onClick={() => pickCompany("")}>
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
                <button
                  className="block text-sm text-left"
                  key={a.id}
                  onClick={() => {
                    openAd(a.id);
                    startEdit(a);
                  }}
                >
                  {a.headline || a.advertiser || a.id}
                </button>
              ))}
            </>
          )}
        </section>
      )}
    </div>
  );
}
