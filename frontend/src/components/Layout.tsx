import { NavLink, Outlet } from "react-router-dom";
import { useStudioState } from "../context/StudioStateContext";
import { usePwa } from "../pwa";
import InstallPrompt from "./InstallPrompt";
import MobileMiniBar from "./MobileMiniBar";
import ToastRack from "./ToastRack";
import { ConfirmDialog } from "./Common";

// Exactly 5 primary tabs on mobile (API docs and Transcribe live in the
// sidebar + System page so the bottom bar stays uncrowded).
const NAV_ITEMS: { to: string; label: string; icon: string; end?: boolean; sidebarOnly?: boolean }[] = [
  { to: "/", label: "Studio", icon: "◉", end: true },
  { to: "/voices", label: "Voices", icon: "◍" },
  { to: "/dialogues", label: "Dialogues", icon: "◈" },
  { to: "/history", label: "History", icon: "◷" },
  { to: "/transcribe", label: "Transcribe", icon: "≋", sidebarOnly: true },
  { to: "/system", label: "System", icon: "⚙" },
];

const navClass = ({ isActive }: { isActive: boolean }) => (isActive ? "active" : "");

function WorkerState() {
  const { health, online, activeGeneration } = useStudioState();

  if (!online) {
    return (
      <div className="worker-state">
        <span className="dot dot-bad" />
        <span>Offline</span>
      </div>
    );
  }
  if (activeGeneration && activeGeneration.status === "generating") {
    const pct = Math.round((activeGeneration.progress || 0) * 100);
    return (
      <div className="worker-state">
        <span className="dot dot-ok" />
        <span>Generating {pct}%</span>
      </div>
    );
  }
  return (
    <div className="worker-state">
      <span className={`dot ${health?.worker_alive ? "dot-ok" : "dot-bad"}`} />
      {health?.worker_alive ? (
        <span>
          Ready ·{" "}
          <span className="mono">
            {health.worker_model
              ? health.worker_model.replace("Qwen3-TTS-12Hz-", "")
              : "no model loaded (loads on first job)"}
          </span>
        </span>
      ) : (
        <span>Worker starting…</span>
      )}
    </div>
  );
}

export default function Layout() {
  const { online, activeGeneration, audio } = useStudioState();
  const pwa = usePwa();

  const jobActive =
    !!activeGeneration &&
    (activeGeneration.status === "queued" || activeGeneration.status === "generating");
  const miniBarVisible = jobActive || !!audio;

  return (
    <div className={`app-shell${miniBarVisible ? " has-minibar" : ""}`}>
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
          <WorkerState />
          <div className="topbar-hint">CPU inference · one job at a time</div>
          {pwa.canNativeInstall && !pwa.isStandalone && (
            <button
              type="button"
              className="btn btn-ghost btn-sm topbar-install"
              onClick={pwa.openInstallPrompt}
              title="Install app"
            >
              ⬇ Install
            </button>
          )}
          <select defaultValue={document.documentElement.dataset.themeMode} id="theme-picker" aria-label="Color theme" title="Auto follows your system theme">
            <option value="auto">Auto</option>
            <option value="light">Light</option>
            <option value="dark">Dark</option>
          </select>
        </header>
        {!online && (
          <div className="notice notice-warn offline-banner" role="alert">
            <strong>Laptop server unreachable — </strong>
            make sure <code>./start.sh --lan</code> is running on your laptop and your phone is on the
            same Wi-Fi or Tailscale network.
          </div>
        )}
        <main className="content">
          <Outlet />
        </main>
        <nav className="mobile-nav" aria-label="Main navigation">
          {NAV_ITEMS.filter((i) => !i.sidebarOnly).map((item) => (
            <NavLink key={item.to} to={item.to} end={item.end} className={({ isActive }) => `mnav-item${isActive ? " active" : ""}`}>
              <span className="mnav-ico" aria-hidden="true">{item.icon}</span>
              <span className="mnav-label">{item.label}</span>
            </NavLink>
          ))}
        </nav>
        <MobileMiniBar />
        <ToastRack />
        <InstallPrompt />
        <ConfirmDialog />
      </div>
    </div>
  );
}
