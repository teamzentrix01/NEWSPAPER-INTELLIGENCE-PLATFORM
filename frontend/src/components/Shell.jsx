"use client";
import { useEffect, useState, useRef } from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import {
  Activity,
  Building2,
  Eye,
  EyeOff,
  FileUp,
  History as HistoryIcon,
  LayoutDashboard,
  LogOut,
  Newspaper,
  ScanSearch,
  UserRound,
  X,
} from "lucide-react";
import { Session } from "../lib/platform";
import { api } from "../lib/api";
export default function Shell({ children }) {
  const [user, setUser] = useState(null),
    [modal, setModal] = useState(false),
    [busy, setBusy] = useState(false),
    [showPassword, setShowPassword] = useState(false),
    [error, setError] = useState("");
  const dialog = useRef(null),
    authVersion = useRef(0);
  useEffect(() => {
    let active = true;
    const version = authVersion.current;
    api("session")
      .then((profile) => {
        if (active && version === authVersion.current) setUser(profile);
      })
      .catch(() => {});
    const expired = () => {
      authVersion.current++;
      setUser(null);
    };
    window.addEventListener("session-expired", expired);
    return () => {
      active = false;
      window.removeEventListener("session-expired", expired);
    };
  }, []);
  useEffect(() => {
    if (modal) dialog.current?.showModal();
  }, [modal]);
  function openAccount() {
    setError("");
    setShowPassword(false);
    setModal(true);
  }
  async function login(e) {
    e.preventDefault();
    setError("");
    setBusy(true);
    authVersion.current++;
    try {
      await api("auth/login", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(Object.fromEntries(new FormData(e.currentTarget))),
      });
      setUser(await api("session"));
      setModal(false);
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  }
  async function logout() {
    setBusy(true);
    setError("");
    try {
      await api("auth/logout", { method: "POST" });
      authVersion.current++;
      setUser(null);
      setModal(false);
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  }
  const pathname = usePathname();
  const navItems = [
    ["/", "Dashboard", LayoutDashboard],
    ["/upload", "Upload newspaper", FileUp],
    ["/viewer", "Page viewer", ScanSearch],
    ["/ads", "Ads & companies", Building2],
    ["/history", "My uploads", HistoryIcon],
  ];
  return (
    <Session.Provider value={{ user, openAccount }}>
      <div className="appFrame">
        <aside className="sidebar">
          <Link href="/" className="brand">
            <span className="brandMark"><Newspaper size={20} /></span>
            <span><strong>NewsIntel</strong><small>Editorial workspace</small></span>
          </Link>
          <div className="sideLabel">Workspace</div>
          <nav aria-label="Main navigation" className="sideNav">
            {navItems.map(([url, title, Icon]) => (
              <Link key={url} href={url} aria-current={pathname === url ? "page" : undefined}>
                <Icon size={18} /> <span>{title}</span>
              </Link>
            ))}
          </nav>
          <div className="sidebarBottom">
            <div className="systemStatus"><span className="statusDot" /><span><strong>System online</strong><small>Local processing enabled</small></span></div>
            <div className="sideFoot"><Activity size={14} /> Intelligence console</div>
          </div>
        </aside>
        <div className="appMain">
          <header className="topbar">
            <div className="topinner shellwide">
              <div className="topContext"><span className="eyebrow">NEWSPAPER INTELLIGENCE</span><span className="contextDivider" /><span className="contextPath">{navItems.find(([url]) => url === pathname)?.[1] || "Workspace"}</span></div>
              <div className="topActions"><span className="liveChip"><span className="statusDot" /> Live</span><button className="btn sec account" onClick={openAccount}><UserRound size={16} /><span>{user ? "My profile" : "Log in"}</span></button></div>
            </div>
          </header>
          <main className="shellwide content" key={user ? user.organization + user.email : "guest"}>{children}</main>
        </div>
      </div>
      {modal && (
        <dialog
          ref={dialog}
          onCancel={() => setModal(false)}
          aria-labelledby="account-title"
        >
          <div className="dialogHead">
            <h2 id="account-title">{user ? "My profile" : "Log in"}</h2>
            <button aria-label="Close" onClick={() => setModal(false)}>
              <X size={17} />
            </button>
          </div>
          {user ? (
            <>
              <dl>
                {[
                  ["Email", user.email],
                  ["Organization", user.organization],
                  ["Role", user.role],
                ].map(([k, v]) => (
                  <div key={k}>
                    <dt>{k}</dt>
                    <dd>{v}</dd>
                  </div>
                ))}
              </dl>
              <button className="account" disabled={busy} onClick={logout}>
                <LogOut size={16} />
                Log out
              </button>
            </>
          ) : (
            <form onSubmit={login}>
              <label>
                Organization ID
                <input required name="organization_id" />
              </label>
              <label>
                Email
                <input
                  required
                  name="email"
                  type="email"
                  autoComplete="username"
                />
              </label>
              <label>
                Password
                <span className="passwordInput">
                  <input
                    required
                    name="password"
                    type={showPassword ? "text" : "password"}
                    autoComplete="current-password"
                  />
                  <button
                    type="button"
                    className="passwordToggle"
                    aria-label={showPassword ? "Hide password" : "Show password"}
                    onClick={() => setShowPassword((visible) => !visible)}
                  >
                    {showPassword ? <EyeOff size={17} /> : <Eye size={17} />}
                  </button>
                </span>
              </label>
              <button className="primary" disabled={busy}>
                {busy ? "Signing in…" : "Log in"}
              </button>
            </form>
          )}
          {error && <p role="alert">{error}</p>}
        </dialog>
      )}
    </Session.Provider>
  );
}
