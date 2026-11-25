"use client";

import { useEffect, useRef, useState } from "react";
import { Upload, ChevronDown, Newspaper, Bookmark, Megaphone, Feather, BriefcaseBusiness, FileText, History, UserRound, LogOut, X } from "lucide-react";
import { api } from "../lib/api";

const icons = {regular_news:Newspaper, important_news:Bookmark, advertisement:Megaphone, editorial:Feather, sponsored:BriefcaseBusiness};
const categories = [
  ["regular_news", "Regular news"], ["important_news", "Important news"],
  ["advertisement", "Advertisements"], ["editorial", "Editorials"], ["sponsored", "Sponsored content"]
];

function Category({ kind, label, paper, count }) {
  const [open, setOpen] = useState(false);
  const [items, setItems] = useState([]);
  const [offset, setOffset] = useState(0);
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    if (!open || !paper || !count) return;
    let active = true;
    setBusy(true); setMessage("");
    const query = new URLSearchParams({newspaper_id: paper, limit: "20", offset: String(offset)});
    const ads = kind === "advertisement";
    if (!ads) query.set("category", kind);
    api((ads ? "advertisements?" : "news?") + query)
      .then(rows => { if (active) setItems(rows); })
      .catch(e => { if (active) setMessage(e.message); })
      .finally(() => { if (active) setBusy(false); });
    return () => { active = false; };
  }, [open, paper, count, offset, kind]);
  const Icon = icons[kind];
  return <li className="category">
    <button className="categoryButton" disabled={!count} aria-expanded={open} onClick={() => setOpen(!open)}>
      <span className={"tile "+kind}><Icon size={19}/></span><span>{label}</span><span className="count">{count ?? "—"}</span>{!!count && <ChevronDown size={16}/>}
    </button>
    {open && !!count && <div className="records">
      {message ? <p role="alert">{message}</p> : busy ? <p>Loading…</p> : items.map(r =>
        <article key={r.id}><strong>{r.headline || "Untitled"}</strong>{(r.summary || r.text) && <p>{r.summary || r.text}</p>}</article>)}
      {count > 20 && <div className="pagination"><button disabled={!offset} onClick={()=>setOffset(offset-20)}>Previous</button>
        <button disabled={offset+20 >= count} onClick={()=>setOffset(offset+20)}>Next</button></div>}
    </div>}
  </li>;
}

function Panel({user,openAccount}) {
  const input = useRef(null), selection = useRef(false);
  const [paper,setPaper]=useState(null), [job,setJob]=useState(null);
  const [counts,setCounts]=useState(null), [status,setStatus]=useState("");
  const [busy,setBusy]=useState(false), [uploads,setUploads]=useState([]), [more,setMore]=useState(false);
  const [revision,refresh]=useState(0), [offset,setOffset]=useState(0), [historyError,setHistoryError]=useState("");
  useEffect(()=>{
    if(!user)return;
    let active=true;
    api("me/uploads?limit=8&offset="+offset).then(result=>{
      if(!active)return;
      setHistoryError("");setUploads(result.items);setMore(result.has_more);
      if(!selection.current && result.items.length){selection.current=true;setPaper(result.items[0]);}
    }).catch(e=>{if(active)setHistoryError(e.message)});
    return ()=>{active=false;};
  },[user,revision,offset]);

  useEffect(() => {
    if (!paper) return;
    let active=true, timer;
    async function update() {
      try {
        const state=await api(job ? "jobs/"+job : "workspace/newspapers/"+paper.id+"/job");
        if(!active) return;
        if(state?.stage?.startsWith("duplicate:")){
          const original=await api("newspapers/"+state.stage.slice(10));
          if(active){setJob(null);setPaper(original);} return;
        }
        const result=await api("newspapers/"+paper.id+"/categories");
        if(!active) return;
        setCounts(result);
        if(state?.status==="failed") { setStatus("Processing failed. "+(state.errors?.at(-1)?.message || "Check the processing job.")); return; }
        if(state && state.status!=="completed"){
          setStatus(state.status==="queued"?"Queued for processing…":"Processing "+state.done+" of "+state.total+" pages…");
          timer=setTimeout(update,2500);
        } else {
          setStatus(Object.values(result).some(n=>n>0)?"":"No classified records for this newspaper.");
        }
      }catch(e){if(active)setStatus(e.message);}
    }
    update(); return ()=>{active=false;clearTimeout(timer);};
  },[paper,job]);

  async function upload(file){
    setBusy(true);setStatus("Uploading PDF…");
    try{
      const name=file.name.replace(/\.pdf$/i,"")||"Newspaper";
      const body=new FormData();body.append("file",file);body.append("name",name);
      const result=await api("newspapers/upload",{method:"POST",body});
      selection.current=true;setCounts(null);setJob(result.job_id);setPaper({id:result.newspaper_id,name});
      setOffset(0);refresh(n=>n+1);
    }catch(e){setStatus(e.message)}finally{setBusy(false)}
  }
  function selectPaper(row){selection.current=true;setCounts(null);setStatus("");setJob(null);setPaper(row);}
  return <main>
    <div className="titleRow"><h1>Admin dashboard</h1>{user?.role!=="viewer"&&<button className="primary" disabled={busy} onClick={()=>user?input.current.click():openAccount()}><Upload size={17}/>{busy?"Uploading…":"Upload PDF"}</button>}</div>
    <input hidden ref={input} type="file" accept=".pdf,application/pdf" onChange={e=>{const f=e.target.files?.[0];e.target.value="";if(f)upload(f)}}/>
    <div className="panels">
      <section aria-labelledby="categories"><div className="sectionHead"><h2 id="categories">Categories</h2><p>{paper?.name || "Select a newspaper to view its records."}</p></div>
        {status && <p role="status">{status}</p>}
        <ul>{categories.map(([kind,label])=><Category key={(paper?.id||"")+kind} kind={kind} label={label} paper={paper?.id} count={counts?.[kind]}/>)}</ul>
      </section>
      <section className="history" aria-labelledby="history"><div className="sectionHead"><History size={19}/><h2 id="history">My uploads</h2></div>
        {historyError&&<p role="alert">{historyError}</p>}
        {uploads.length===0?<p className="empty">{user?"Your uploaded newspapers will appear here.":"Sign in to view your upload history."}</p>:<ul>{uploads.map(r=><li key={r.entry_id}><button className="historyRow" aria-pressed={paper?.id===r.id} onClick={()=>selectPaper(r)}><FileText size={18}/><span><strong>{r.name}</strong><small>{new Date(r.created_at).toLocaleDateString(undefined,{day:"numeric",month:"short",year:"numeric"})}</small></span></button></li>)}</ul>}
        {(offset>0||more)&&<div className="pagination"><button disabled={!offset} onClick={()=>setOffset(offset-8)}>Previous</button><button disabled={!more} onClick={()=>setOffset(offset+8)}>Next</button></div>}
      </section>
    </div>
  </main>;
}

export default function Dashboard(){
  const [user,setUser]=useState(null),[modal,setModal]=useState(false),[busy,setBusy]=useState(false),[error,setError]=useState("");
  const dialog=useRef(null), authVersion=useRef(0);
  useEffect(()=>{
    let active=true;
    const version=authVersion.current;
    api("session").then(profile=>{if(active&&version===authVersion.current)setUser(profile)}).catch(()=>{});
    const expired=()=>{authVersion.current++;setUser(null);};
    window.addEventListener("session-expired",expired);
    return ()=>{active=false;window.removeEventListener("session-expired",expired)};
  },[]);
  useEffect(()=>{if(modal)dialog.current?.showModal()},[modal]);
  function openAccount(){setError("");setModal(true)}
  async function login(e){
    e.preventDefault();setError("");setBusy(true);authVersion.current++;
    try{await api("auth/login",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(Object.fromEntries(new FormData(e.currentTarget)))});
      setUser(await api("session"));setModal(false);
    }catch(e){setError(e.message)}finally{setBusy(false)}
  }
  async function logout(){
    setBusy(true);setError("");
    try{await api("auth/logout",{method:"POST"});authVersion.current++;setUser(null);setModal(false);}
    catch(e){setError(e.message)}finally{setBusy(false)}
  }
  return <><header className="topbar"><div className="topInner"><span className="brand"><span className="mark"><Newspaper size={23}/></span>Pressroom</span><button className="account" onClick={openAccount}><UserRound size={16}/>{user?"My profile":"Log in"}</button></div></header>
    <Panel key={user?user.organization+user.email:"guest"} user={user} openAccount={openAccount}/>
    {modal&&<dialog ref={dialog} onCancel={()=>setModal(false)} aria-labelledby="account-title"><div className="dialogHead"><h2 id="account-title">{user?"My profile":"Log in"}</h2><button aria-label="Close" onClick={()=>setModal(false)}><X size={17}/></button></div>
      {user?<><dl>{[["Email",user.email],["Organization",user.organization],["Role",user.role]].map(([k,v])=><div key={k}><dt>{k}</dt><dd>{v}</dd></div>)}</dl><button className="account" disabled={busy} onClick={logout}><LogOut size={16}/>Log out</button></>:<form onSubmit={login}><label>Organization ID<input required name="organization_id"/></label><label>Email<input required name="email" type="email" autoComplete="username"/></label><label>Password<input required name="password" type="password" autoComplete="current-password"/></label><button className="primary" disabled={busy}>{busy?"Signing in…":"Log in"}</button></form>}
      {error&&<p role="alert">{error}</p>}
    </dialog>}</>;
}
