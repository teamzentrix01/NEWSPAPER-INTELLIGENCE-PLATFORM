"use client";
import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { api } from "../lib/api";
import { useSession, useExport } from "../lib/platform";
export default function Upload() {
  const { user, openAccount } = useSession(),
    [mode, setMode] = useState("pdf"),
    [file, setFile] = useState(null),
    [url, setUrl] = useState(""),
    [drag, setDrag] = useState(false),
    [form, setForm] = useState({ name: "", edition: "", date: "" }),
    [job, setJob] = useState(null),
    [jobId, setJobId] = useState(""),
    [paperId, setPaperId] = useState(""),
    [message, setMessage] = useState(""),
    [busy, setBusy] = useState(false),
    [retryNonce, setRetryNonce] = useState(0),
    ref = useRef(null);
  const [exportPaper, exportMessage, exportBusy] = useExport();
  const finished = job?.done || 0;
  const extracted = job?.extracted ?? finished;
  const total = job?.total || 0;
  const set = (k) => (e) => setForm({ ...form, [k]: e.target.value });
  function choose(f) {
    if (!f) return;
    setFile(f);
    if (!form.name || form.name === file?.name.replace(/\.pdf$/i, ""))
      setForm({ ...form, name: f.name.replace(/\.pdf$/i, "") });
  }
  useEffect(() => {
    if (!jobId) return;
    const controller = new AbortController();
    let active = true,
      timer,
      retryDelay = 4000;
    async function poll() {
      try {
        const j = await api("jobs/" + jobId, { signal: controller.signal });
        if (!active) return;
        retryDelay = 4000;
        setMessage("");
        setJob(j);
        if (!["failed", "completed", "cancelled"].includes(j.status))
          timer = setTimeout(poll, 4000);
      } catch (e) {
        if (!active) return;
        if (e.status && e.status < 500) {
          setMessage(e.message);
          return;
        }
        retryDelay = Math.min(15000, retryDelay * 2);
        setMessage("Connection interrupted. Reconnecting to check job progress…");
        timer = setTimeout(poll, retryDelay);
      }
    }
    poll();
    return () => {
      active = false;
      controller.abort();
      clearTimeout(timer);
    };
  }, [jobId, retryNonce]);
  async function submit() {
    if (!user) {
      openAccount();
      return;
    }
    if (
      !form.name.trim() ||
      (mode === "pdf" && !file) ||
      (mode === "url" && !url.startsWith("https://"))
    ) {
      setMessage(
        "Enter a publication name and select a PDF or a registered HTTPS URL.",
      );
      return;
    }
    setBusy(true);
    setMessage("");
    try {
      const meta = {
        name: form.name.trim(),
        edition: form.edition || null,
        publication_date: form.date || null,
      };
      let result;
      if (mode === "pdf") {
        const body = new FormData();
        for (const [k, v] of Object.entries(meta)) if (v) body.append(k, v);
        body.append("file", file);
        result = await api("newspapers/upload", { method: "POST", body });
      } else
        result = await api("newspapers/ingest-url", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ ...meta, url }),
        });
      setJob(null);
      setJobId(result.job_id);
      setPaperId(result.newspaper_id);
    } catch (e) {
      setMessage(e.message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <div className="space-y-5 max-w-3xl">
      <div>
        <h1 className="text-xl font-bold">Upload or ingest</h1>
        <p className="mu text-sm">Once a new upload is accepted, processing stops for your earlier uploads in this workspace.</p>
      </div>
      <div className="card p-5 space-y-4">
        <div className="flex gap-2">
          <button
            onClick={() => setMode("pdf")}
            className={"btn " + (mode === "pdf" ? "pri" : "sec")}
          >
            PDF upload
          </button>
          <button
            onClick={() => setMode("url")}
            className={"btn " + (mode === "url" ? "pri" : "sec")}
          >
            E-paper URL
          </button>
        </div>
        {mode === "pdf" ? (
          <div
            role="button"
            tabIndex={0}
            onKeyDown={(e) => {
              if (e.key === "Enter" || e.key === " ") {
                e.preventDefault();
                ref.current.click();
              }
            }}
            onClick={(e) => {
              if (e.target !== ref.current) ref.current.click();
            }}
            onDragOver={(e) => {
              e.preventDefault();
              setDrag(true);
            }}
            onDragLeave={() => setDrag(false)}
            onDrop={(e) => {
              e.preventDefault();
              setDrag(false);
              choose(e.dataTransfer.files[0]);
            }}
            className={
              "rounded-xl border-2 border-dashed p-10 text-center cursor-pointer " +
              (drag ? "border-indigo-500 bg-indigo-500/10" : "bd")
            }
          >
            <input
              ref={ref}
              type="file"
              accept="application/pdf"
              className="hidden"
              onChange={(e) => choose(e.target.files[0])}
            />
            <div className="text-3xl">PDF</div>
            <div className="font-medium mt-2">
              {file
                ? file.name
                : "Drag and drop a PDF here, or click to browse"}
            </div>
            <div className="mu text-xs mt-1">
              {file
                ? Math.round(file.size / 1024) + " KB"
                : "PDF document · encrypted files are rejected"}
            </div>
          </div>
        ) : (
          <div>
            <label className="text-sm font-medium">E-newspaper URL</label>
            <input
              className="inp mt-1"
              placeholder="https://epaper.example.com/..."
              aria-label="E-newspaper URL"
              value={url}
              onChange={(e) => setUrl(e.target.value)}
            />
            <p className="mu text-xs mt-1">
              Only sources you are authorized to access. Private IPs are
              blocked.
            </p>
          </div>
        )}
        <div className="grid sm:grid-cols-2 gap-3">
          <div>
            <label className="text-sm font-medium">Newspaper name</label>
            <input
              className="inp mt-1"
              aria-label="Newspaper name"
              value={form.name}
              onChange={set("name")}
              placeholder="e.g. Dainik Jagran"
            />
          </div>
          <div>
            <label className="text-sm font-medium">Edition</label>
            <input
              className="inp mt-1"
              aria-label="Edition"
              value={form.edition}
              onChange={set("edition")}
              placeholder="e.g. Agra"
            />
          </div>
          <div>
            <label className="text-sm font-medium">Publication date</label>
            <input
              aria-label="Publication date"
              type="date"
              className="inp mt-1"
              value={form.date}
              onChange={set("date")}
            />
          </div>
          <div>
            <label className="text-sm font-medium">Language</label>
            <select
              aria-label="Language"
              className="inp mt-1"
              value="Auto-detect"
              disabled
            >
              {["Auto-detect"].map((l) => (
                <option key={l}>{l}</option>
              ))}
            </select>
          </div>
        </div>
        <div className="flex gap-2 justify-end">
          <button
            className="btn sec"
            onClick={() => {
              setFile(null);
              setUrl("");
              setJobId("");
              setJob(null);
              setMessage("");
              setForm({ name: "", edition: "", date: "", lang: "Auto-detect" });
            }}
          >
            Reset
          </button>
          <button
            className="btn pri"
            disabled={busy || user?.role === "viewer"}
            onClick={submit}
          >
            Start processing
          </button>
        </div>
      </div>
      {message && <p role="status">{message}</p>}
      {jobId && (
        <div className="card p-5 space-y-3">
          <div className="flex justify-between gap-2">
            <h2 className="font-semibold">Processing job</h2>
            <span>{job?.status || "Queued"}</span>
          </div>
          <small className="mu break-all">{jobId}</small>
          <progress
            className="w-full accent-indigo-600"
            aria-label="Page reading and ad analysis"
            value={total ? extracted + finished : undefined}
            max={2 * total || 1}
          />
          <p className="text-sm" aria-live="polite">
            {total ? `Text read on ${extracted} of ${total} pages · Ad analysis complete on ${finished} of ${total}`
              : job?.stage || "Preparing newspaper"}
          </p>
          {job?.status === "processing" && total > finished && (
            <p className="mu text-sm">
              {job.stage === "parallel" ? "Reading and checking pages in parallel…"
                : extracted > finished ? `Checking ads on page ${finished + 1}…`
                : `Reading text and layout on page ${finished + 1}…`}
            </p>
          )}
          {job?.status === "cancelled" && (
            <p role="status">Processing stopped because you started a newer upload.</p>
          )}
          {job?.status === "failed" && job.errors?.at(-1) && (
            <p role="alert">{job.errors.at(-1).message}</p>
          )}
          {job?.status === "failed" && (
            <button
              className="btn pri"
              disabled={busy}
              onClick={async () => {
                setBusy(true);
                setMessage("");
                try {
                  await api("jobs/" + jobId + "/retry", { method: "POST" });
                  setJob({ ...job, status: "queued", errors: [] });
                  setRetryNonce((n) => n + 1);
                } catch (e) {
                  setMessage(e.message);
                } finally {
                  setBusy(false);
                }
              }}
            >
              Retry processing
            </button>
          )}
          {job?.status === "completed" && (
            <div className="flex flex-wrap gap-2">
              <Link className="btn pri" href={"/viewer?paper=" + paperId}>
                Open page viewer
              </Link>
              <Link className="btn sec" href={"/ads?paper=" + paperId}>View ad register</Link>
              <button
                className="btn sec"
                disabled={exportBusy}
                onClick={() => exportPaper([paperId])}
              >
                Download Excel
              </button>
            </div>
          )}
          {exportMessage && <p role="status">{exportMessage}</p>}
        </div>
      )}
    </div>
  );
}
