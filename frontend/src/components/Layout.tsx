import { useEffect, useState } from "react";
import { NavLink, Outlet } from "react-router-dom";
import { apiGet } from "../api";

interface Health {
  status: string;
  worker_alive: boolean;
  worker_model: string | null;
  scheduler_active: boolean;
}

const NAV_ITEMS = [
  { to: "/", label: "Studio", icon: "◉", end: true },
  { to: "/voices", label: "Voices", icon: "◍" },
  { to: "/dialogues", label: "Dialogues", icon: "◈" },
  { to: "/history", label: "History", icon: "◷" },
  { to: "/system", label: "System", icon: "⚙" },
];

const navClass = ({ isActive }: { isActive: boolean }) => (isActive ? "active" : "");

export default function Layout() {
  const [health, setHealth] = useState<Health | null>(null);
  const [online, setOnline] = useState(true);

  useEffect(() => {
    let stop = false;
    const poll = async () => {
      try {
        const h = await apiGet<Health>("/api/health");
        if (!stop) {
          setHealth(h);
          setOnline(true);
        }
      } catch {
        if (!stop) setOnline(false);
      }
    };
    poll();
    const t = setInterval(poll, 4000);
    return () => {
      stop = true;
      clearInterval(t);
    };
  }, []);

  return (
    <div className="app-shell">
      <aside className="sidebar">
        <div className="brand">
          <div className="brand-mark">Q3</div>
          <div>
            <div className="brand-name">Qwen3-TTS Studio</div>
            <div className="brand-sub">Local voice cloning</div>
          </div>
        </div>
        <nav className="nav" aria-label="Main navigation">
          {NAV_ITEMS.map((item) => (
            <NavLink key={item.to} to={item.to} end={item.end} className={navClass}>
              <span className="nav-ico" aria-hidden="true">{item.icon}</span> {item.label}
            </NavLink>
          ))}
          <a href="/docs" target="_blank" rel="noopener noreferrer">
            <span className="nav-ico" aria-hidden="true">↗</span> API docs
          </a>
        </nav>
        <div className="sidebar-foot">
          <div className="foot-line">100% local inference</div>
          <div className="foot-line dim">Apache-2.0 · Qwen3-TTS</div>
        </div>
      </aside>
      <div className="main-col">
        <header className="topbar">
          <div className="topbar-brand" aria-hidden="true">
            <span className="brand-mark brand-mark-sm">Q3</span>
          </div>
          <div className="worker-state">
            <span className={`dot ${online && health?.worker_alive ? "dot-ok" : "dot-bad"}`} />
            {!online ? (
              <span>Backend unreachable</span>
            ) : health?.worker_alive ? (
              <span>
                Worker ready ·{" "}
                <span className="mono">
                  {health.worker_model ? health.worker_model.replace("Qwen3-TTS-12Hz-", "") : "no model loaded (loads on first job)"}
                </span>
              </span>
            ) : (
              <span>Worker starting…</span>
            )}
          </div>
          <div className="topbar-hint">CPU inference · one job at a time</div>
          <select defaultValue={document.documentElement.dataset.themeMode} id="theme-picker" aria-label="Color theme" title="Auto follows your system theme">
            <option value="auto">Auto</option>
            <option value="light">Light</option>
            <option value="dark">Dark</option>
          </select>
        </header>
        <main className="content">
          <Outlet />
        </main>
        <nav className="mobile-nav" aria-label="Main navigation">
          {NAV_ITEMS.map((item) => (
            <NavLink key={item.to} to={item.to} end={item.end} className={({ isActive }) => `mnav-item${isActive ? " active" : ""}`}>
              <span className="mnav-ico" aria-hidden="true">{item.icon}</span>
              <span className="mnav-label">{item.label}</span>
            </NavLink>
          ))}
          <a className="mnav-item" href="/docs" target="_blank" rel="noopener noreferrer">
            <span className="mnav-ico" aria-hidden="true">↗</span>
            <span className="mnav-label">Docs</span>
          </a>
        </nav>
      </div>
    </div>
  );
}
