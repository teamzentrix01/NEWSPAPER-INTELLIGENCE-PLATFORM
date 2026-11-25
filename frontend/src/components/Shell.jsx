"use client";
import { useEffect, useState, useRef } from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { Newspaper, UserRound, X, LogOut } from "lucide-react";
import { Session } from "../lib/platform";
import { api } from "../lib/api";
export default function Shell({ children }) {
  const [user, setUser] = useState(null),
    [modal, setModal] = useState(false),
    [busy, setBusy] = useState(false),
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
  return (
    <Session.Provider value={{ user, openAccount }}>
      <header className="topbar">
        <div className="shellwide topinner">
          <Link href="/" className="brand">
            <Newspaper size={22} />
            Newspaper Intelligence
          </Link>
          <nav aria-label="Main navigation">
            {[
              ["/", "Dashboard"],
              ["/upload", "Upload"],
              ["/viewer", "Page viewer"],
              ["/ads", "Ads & companies"],
              ["/history", "My uploads"],
            ].map(([url, title]) => (
              <Link
                key={url}
                href={url}
                aria-current={pathname === url ? "page" : undefined}
              >
                {title}
              </Link>
            ))}
          </nav>
          <button className="btn sec account" onClick={openAccount}>
            <UserRound size={16} />
            {user ? "My profile" : "Log in"}
          </button>
        </div>
      </header>
      <div
        className="shellwide content"
        key={user ? user.organization + user.email : "guest"}
      >
        {children}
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
                <input
                  required
                  name="password"
                  type="password"
                  autoComplete="current-password"
                />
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
