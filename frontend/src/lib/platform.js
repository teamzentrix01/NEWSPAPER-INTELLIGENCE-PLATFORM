"use client";
import { createContext, useContext, useEffect, useState } from "react";
import { api } from "./api";
export const Session = createContext(null);
export const useSession = () => useContext(Session);
export const names = {
  regular_news: "Regular News",
  important_news: "Important News",
  advertisement: "Advertisement",
  editorial: "Editorial",
  sponsored: "Sponsored Content",
};
export async function all(path) {
  const result = [];
  for (let offset = 0; ; offset += 200) {
    const rows = await api(
      path + (path.includes("?") ? "&" : "?") + "limit=200&offset=" + offset,
    );
    result.push(...rows);
    if (rows.length < 200) return result;
  }
}
export function useRead(load, deps, enabled = true) {
  const { user } = useSession(),
    [value, set] = useState(null),
    [error, fail] = useState("");
  useEffect(() => {
    let current = true;
    set(null);
    fail("");
    if (user && enabled)
      load()
        .then((v) => {
          if (current) set(v);
        })
        .catch((e) => {
          if (current) fail(e.message);
        });
    return () => {
      current = false;
    };
  }, [user, enabled, ...deps]);
  return [value, error];
}
export function useExport() {
  const [msg, set] = useState(""),
    [busy, wait] = useState(false);
  async function run(ids) {
    if (!ids.length || busy) return;
    wait(true);
    set("Preparing workbook…");
    try {
      const r = await api("reports/export", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ newspaper_ids: [...new Set(ids)] }),
      });
      for (let i = 0; i < 60; i++) {
        const job = await api("jobs/" + r.job_id);
        if (job.status === "completed") {
          location.assign("/api/reports/" + r.export_id + "/download");
          set("Workbook ready.");
          return;
        }
        if (job.status === "failed")
          throw Error(job.errors?.at(-1)?.message || "Export failed.");
        await new Promise((resolve) => setTimeout(resolve, 2000));
      }
      set(
        "Export is still queued. Check that the background worker is running.",
      );
    } catch (e) {
      set(e.message);
    } finally {
      wait(false);
    }
  }
  return [run, msg, busy];
}
