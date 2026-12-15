"use client";

import { useEffect, useRef, useState } from "react";
import { CheckCircle2, ChevronDown, ChevronLeft, ChevronRight, Plus, Search, Tags, X } from "lucide-react";
import { api } from "../lib/api";
import { useRead, useSession } from "../lib/platform";
import styles from "./CategoryMaster.module.css";

function TopicForm({ types, onClose, onSave }) {
  const dialog = useRef(null);
  const nextGroup = useRef(1);
  const [groups, setGroups] = useState([0]);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => {
    dialog.current.showModal();
  }, []);

  async function submit(event) {
    event.preventDefault();
    if (saving) return;
    setError("");
    const values = new FormData(event.currentTarget);
    const read = (name) => String(values.get(name) || "").trim();
    const subcategories = Object.create(null);
    for (const group of groups) {
      const name = read("sub-" + group);
      const terms = read("keywords-" + group).split(/[,،，\n]+/).map((s) => s.trim()).filter(Boolean);
      if (!name || !terms.length) return setError("Enter a name and keywords for each subcategory.");
      if (Object.hasOwn(subcategories, name)) return setError("Give each subcategory a different name.");
      subcategories[name] = terms;
    }
    setSaving(true);
    try {
      const topic = await api("ad-categories", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          topic: read("topic"), primary: read("primary"), ad_type: read("ad_type"), subcategories,
        }),
      });
      onSave(topic);
    } catch (err) {
      setError(err.message);
      setSaving(false);
    }
  }

  return (
    <dialog ref={dialog} className={styles.dialog} aria-labelledby="add-topic-title"
      onCancel={(e) => { e.preventDefault(); if (!saving) onClose(); }}>
      <div className="dialogHead">
        <h2 id="add-topic-title">Add topic</h2>
        <button type="button" aria-label="Close" onClick={onClose} disabled={saving}><X size={19} /></button>
      </div>
      <p className="mu text-sm mt-1">Your organization can use this topic on new uploads.</p>
      <form onSubmit={submit}>
        <div className={styles.fields}>
          <label>Topic name
            <input className="inp" name="topic" autoFocus required maxLength={120} placeholder="e.g. Hearing aids" />
          </label>
          <label>Primary category
            <input className="inp" name="primary" required maxLength={120} placeholder="e.g. Healthcare" />
          </label>
        </div>
        <label>Notice / Ad type
          <select className="inp" name="ad_type" defaultValue="display" required>
            {Object.entries(types).filter(([key, value]) => value !== types.display || key === "display")
              .map(([key, value]) => <option key={key} value={key}>{value}</option>)}
          </select>
        </label>
        {groups.map((group, i) => (
          <fieldset key={group} className={styles.group}>
            <div className="flex items-center justify-between gap-2">
              <label htmlFor={"sub-" + group}>Subcategory {groups.length > 1 ? i + 1 : ""}</label>
              {groups.length > 1 && <button type="button" className={styles.remove}
                onClick={() => setGroups((items) => items.filter((key) => key !== group))}>
                Remove
              </button>}
            </div>
            <input className="inp" id={"sub-" + group} name={"sub-" + group}
              placeholder="e.g. Digital hearing devices" required maxLength={120} />
            <label>Keywords
              <textarea className="inp" name={"keywords-" + group} required rows={3}
                placeholder="hearing aid, hearing test, श्रवण यंत्र" />
            </label>
            <small>Separate Hindi or English keywords with commas or new lines.</small>
          </fieldset>
        ))}
        {groups.length < 30 && <button type="button" className={styles.addGroup}
          onClick={() => setGroups([...groups, nextGroup.current++])}>
          <Plus size={15} /> Add subcategory
        </button>}
        {error && <p role="alert" className="text-sm">{error}</p>}
        <div className="flex justify-end gap-2">
          <button type="button" className="btn sec" onClick={onClose} disabled={saving}>Cancel</button>
          <button className="btn pri" disabled={saving}>{saving ? "Saving…" : "Save topic"}</button>
        </div>
      </form>
    </dialog>
  );
}

function TopicRow({ topic, number, type, searching }) {
  const [expanded, setExpanded] = useState(searching);
  const groups = Object.entries(topic.subcategories);
  const count = groups.reduce((total, [, terms]) => total + terms.length, 0);
  const id = "keywords-" + topic.id;
  return <>
    <tr className={styles.row}>
      <td className={styles.number}>{number}</td>
      <th scope="row">
        {topic.topic}
        {topic.custom && <span className={styles.badge}>Custom</span>}
      </th>
      <td data-label="Primary category">{topic.primary}</td>
      <td data-label="Notice / Ad type">{type}</td>
      <td>
        <button className={styles.expand} aria-controls={id} aria-expanded={expanded}
          aria-label={(expanded ? "Hide keywords for " : "Show keywords for ") + topic.topic}
          onClick={() => setExpanded(!expanded)}>
          <span>{groups.length === 1 ? groups[0][0] : groups.length + " subcategories"}
            <small>{count} keyword{count !== 1 && "s"}</small>
          </span>
          <ChevronDown size={16} />
        </button>
      </td>
    </tr>
    <tr id={id} className={styles.details} hidden={!expanded}>
      <td colSpan={5}>
        {expanded && groups.map(([name, keywords]) => (
          <div key={name}>
            <strong>{name}</strong>
            <div className={styles.keywords}>
              {keywords.map((keyword) => <span key={keyword}>{keyword}</span>)}
            </div>
          </div>
        ))}
      </td>
    </tr>
  </>;
}

function Pager({ offset, limit, total, go }) {
  const current = Math.floor(offset / limit) + 1;
  const last = Math.max(1, Math.ceil(total / limit));
  const pages = [...new Set([1, current - 1, current, current + 1, last])]
    .filter((n) => n >= 1 && n <= last).sort((a, b) => a - b);
  return (
    <footer className={styles.footer}>
      <span>{offset + 1}–{Math.min(total, offset + limit)} of {total} topics</span>
      <nav aria-label="Topic pages">
        <button type="button" aria-label="Previous page" disabled={current === 1}
          onClick={() => go(current - 1)}><ChevronLeft size={16} /></button>
        {pages.map((n, i) => (
          <span className="flex items-center" key={n}>
            {i > 0 && n - pages[i - 1] > 1 && <span className="px-1" aria-hidden="true">…</span>}
            <button type="button" aria-label={"Page " + n}
              aria-current={n === current ? "page" : undefined} onClick={() => go(n)}>{n}</button>
          </span>
        ))}
        <button type="button" aria-label="Next page" disabled={current >= last}
          onClick={() => go(current + 1)}><ChevronRight size={16} /></button>
      </nav>
    </footer>
  );
}

export default function CategoryMaster() {
  const { user, openAccount } = useSession();
  const [term, setTerm] = useState("");
  const [query, setQuery] = useState({ q: "", offset: 0, limit: 10, version: 0 });
  const [adding, setAdding] = useState(false);
  const [saved, setSaved] = useState("");
  const { q, offset, limit, version } = query;
  const waiting = term.trim() !== q;
  useEffect(() => {
    if (!waiting) return;
    const timer = setTimeout(() => {
      setQuery((previous) => ({ ...previous, offset: 0, q: term.trim() }));
    }, 300);
    return () => clearTimeout(timer);
  }, [term, waiting]);

  const [data, error] = useRead(async () => {
    const page = await api("ad-categories?" + new URLSearchParams({ q, limit, offset }));
    if (!Number.isInteger(page.total)) throw new Error("Restart the backend to load Category Master.");
    return page;
  }, [q, limit, offset, version], !waiting);

  function changePage(values) {
    setSaved("");
    setQuery((previous) => ({ ...previous, ...values }));
  }
  function added(topic) {
    setAdding(false);
    setTerm("");
    setSaved(topic.topic);
    setQuery((previous) => ({ ...previous, q: "", offset: 0, version: previous.version + 1 }));
  }

  return (
    <div className="space-y-5">
      <header className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold">Category Master</h1>
          <p className="mu text-sm mt-1">Topics and keywords used to detect newspaper advertisements</p>
        </div>
        {user && user.role !== "viewer" && (
          <button type="button" className="btn pri inline-flex items-center gap-2" disabled={!data || waiting}
            onClick={() => setAdding(true)}><Plus size={17} /> Add topic</button>
        )}
      </header>
      {!user ? <div className="card p-6 text-center">
        <p className="mu mb-3">Log in to view your category master.</p>
        <button type="button" className="btn pri" onClick={openAccount}>Log in</button>
      </div> : <>
        {saved && <p role="status" className={styles.success}>
          <CheckCircle2 size={17} /> {saved} was added. New uploads will use its keywords.
        </p>}
        <section className="card overflow-hidden" aria-label="Advertisement topics">
          <div className={styles.toolbar}>
            <div className={styles.search}>
              <Search size={17} />
              <input className="inp" type="search" maxLength={150} aria-label="Search topics and keywords"
                placeholder="Search topics, categories or keywords" value={term}
                onChange={(e) => { setTerm(e.target.value); setSaved(""); }} />
            </div>
            <label className="mu text-sm flex items-center gap-2">Rows per page
              <select className="inp w-auto" value={limit} disabled={waiting}
                onChange={(e) => changePage({ offset: 0, limit: Number(e.target.value) })}>
                {[10, 25, 50, 100].map((n) => <option key={n} value={n}>{n}</option>)}
              </select>
            </label>
          </div>
          {error ? <div className="p-6 text-center space-y-3">
            <p role="alert">{error}</p>
            <button className="btn sec" onClick={() => changePage({ version: version + 1 })}>Retry</button>
          </div> : !data || waiting ? <p className="mu py-10 text-center" role="status">Loading topics…</p>
          : data.topics.length === 0 ? <div className="py-12 px-4 text-center space-y-3">
            <Tags className="mx-auto text-slate-400" size={24} />
            <p role="status">{q ? "No topics match your search." : "No topics available."}</p>
            {q && <button className="btn sec" onClick={() => setTerm("")}>Clear search</button>}
          </div> : <>
            <table className={styles.table}>
              <thead><tr>
                <th scope="col">#</th><th scope="col">Topic</th><th scope="col">Primary category</th>
                <th scope="col">Notice / Ad type</th><th scope="col">Subcategories &amp; keywords</th>
              </tr></thead>
              <tbody>
                {data.topics.map((topic, index) =>
                  <TopicRow key={topic.id} topic={topic} type={data.ad_types[topic.ad_type]}
                    number={offset + index + 1} searching={!!q} />
                )}
              </tbody>
            </table>
            <Pager offset={offset} limit={limit} total={data.total}
              go={(n) => changePage({ offset: (n - 1) * limit })} />
          </>}
        </section>
        {adding && data && <TopicForm types={data.ad_types} onClose={() => setAdding(false)} onSave={added} />}
      </>}
    </div>
  );
}
