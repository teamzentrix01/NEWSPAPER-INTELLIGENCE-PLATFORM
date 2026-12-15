"use client";
import { useState } from "react";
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

export default function Ads({ initialTab, paperId }) {
  const { user } = useSession(),
    [tab, setTab] = useState(initialTab),
    [selectedCompany, pickCompany] = useState(""),
    [selectedAd, pickAd] = useState(""),
    [edit, setEdit] = useState(emptyEdit),
    [note, setNote] = useState(""),
    [busySave, setBusySave] = useState(false),
    [deleting, setDeleting] = useState(false),
    [deleteMessage, setDeleteMessage] = useState(""),
    [version, refresh] = useState(0);
  const [data, err] = useRead(async () => {
    const [ads, companies] = await Promise.all([
      all(paperId ? "advertisements?newspaper_id=" + encodeURIComponent(paperId) : "advertisements"),
      paperId ? [] : all("companies"),
    ]);
    return { ads, companies };
  }, [version, paperId]);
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
    ads = (data?.ads || []).filter((a) => a.status !== "deleted")
      .sort((a, b) => paperId
        ? a.page_number - b.page_number || a.bbox[1] - b.bbox[1] || a.bbox[0] - b.bbox[0] || a.id.localeCompare(b.id)
        : (b.confidence || 0) - (a.confidence || 0)),
    index = new Map(companies.map((c) => [c.id, c]));
  async function deleteAll() {
    const ids = ads.map((ad) => ad.id);
    if (!ids.length || deleting || !window.confirm(
      "Permanently delete all " + ids.length + " advertisements from this " + (paperId ? "newspaper" : "workspace") + "? Newspapers and companies will be kept. This cannot be undone."
    )) return;
    setDeleting(true);
    setDeleteMessage("");
    try {
      const result = await api("advertisements/bulk-delete", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ids }),
      });
      pickAd("");
      setDeleteMessage(result.deleted + " advertisements deleted.");
      refresh((n) => n + 1);
    } catch (error) {
      setDeleteMessage(error.message);
    } finally {
      setDeleting(false);
    }
  }
  const exportIds =
    tab === "ads"
      ? ads.map((a) => a.paper_id)
      : ads
          .filter((a) => companies.some((c) => c.id === a.company_id))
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

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold">{paperId ? "Advertisement register" : "Ad and company intelligence"}</h1>
          <p className="mu text-sm">
            {paperId ? [ads[0]?.publication, ads.length + " advertisements"].filter(Boolean).join(" · ") : "Review ads, correct extractions, and export Excel-ready registers"}
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
        {tab === "ads" && <Link className="btn sec" href="/category-master">Category Master</Link>}
        {tab === "ads" && user && user.role !== "viewer" && (
          <button className="btn sec" style={{ color: "#b42318", borderColor: "#f4b4ae" }}
            disabled={deleting || busySave || !ads.length} onClick={deleteAll}>
            {deleting ? "Deleting…" : "Delete All (" + ads.length + ")"}
          </button>
        )}
        <button
          className="btn pri"
          disabled={!exportIds.length || busy || user?.role === "viewer"}
          title="Export workbooks for the matching newspapers"
          onClick={() => exportPaper(exportIds)}
        >
          Export Excel
        </button>
        </div>
      </div>
      {tab === "ads" && deleteMessage && <p role="status">{deleteMessage}</p>}
      <div className="flex gap-2">
        {paperId ? <>
          <Link className="btn sec" href={"/viewer?paper=" + paperId}>Page viewer</Link>
          <Link className="btn sec" href="/ads">All advertisements</Link>
        </> : ["ads", "companies"].map((t) => (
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
                ? ads.map((a, i) => {
                    const { width, height, area, size } = adMetrics(a);
                    return (
                      <tr className="border-b bd align-top" key={a.id}>
                        <td className="py-2 px-2">{i + 1}</td>
                        <td className="px-2">{a.publication || "—"}</td>
                        <td className="px-2">{a.edition || "Needs review"}</td>
                        <td className="px-2 whitespace-nowrap">
                          {a.issue_date ? fmtDate(a.issue_date) : "Needs review"}
                        </td>
                        <td className="px-2"><Link className="underline" href={"/viewer?paper=" + a.paper_id + "&page=" + a.page_id}>{a.page_number ?? "—"}</Link></td>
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
                        <td className="px-2">{a.notice_label || noticeLabel(a.ad_type)}</td>
                        <td className="px-2 bg-yellow-100 font-semibold whitespace-nowrap">
                          {a.actual_ad_size ||
                            (width != null && height != null
                              ? `${width} x ${height}`
                              : "—")}
                        </td>
                      </tr>
                    );
                  })
                : companies.map((c) => (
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
        {!(tab === "ads" ? ads : companies).length && (
          <p className="empty">
            {user ? "No records yet." : "Log in to view records."}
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
                    ["Ad type", detail.notice_label || noticeLabel(detail.ad_type)],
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
