// First-visit install sheet. Adapts to the client's real context:
//   1. Chromium native `beforeinstallprompt` (HTTPS / localhost)
//   2. iOS Safari "Share → Add to Home Screen" guide
//   3. Plain-HTTP LAN fallback (honest about HTTPS requirements)
import { useEffect, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { usePwa } from "../pwa";

const SHOW_DELAY_MS = 1200;

export default function InstallPrompt() {
  const pwa = usePwa();
  const navigate = useNavigate();
  const [delayElapsed, setDelayElapsed] = useState(false);

  useEffect(() => {
    const t = window.setTimeout(() => setDelayElapsed(true), SHOW_DELAY_MS);
    return () => window.clearTimeout(t);
  }, []);

  const visible =
    (delayElapsed && !pwa.isStandalone && !pwa.dismissed) || pwa.forceOpen;

  if (!visible) return null;

  // Never nag an installed app about installing.
  if (pwa.isStandalone && !pwa.forceOpen) return null;

  const native = pwa.canNativeInstall;
  const ios = pwa.isIos;
  const insecure = !pwa.isSecureContext;

  let title: string;
  let body: React.ReactNode;
  let primary: { label: string; onClick: () => void } | null = null;

  if (native) {
    title = "Install Qwen3-TTS Studio";
    body = (
      <>
        Add to your home screen for full-screen controls and fast launch — it
        works offline once installed.
      </>
    );
    primary = {
      label: "Install app",
      onClick: () => {
        pwa.triggerInstall().then((outcome) => {
          if (outcome !== "accepted") pwa.dismiss();
        });
      },
    };
  } else if (ios) {
    title = "Install on iPhone / iPad";
    body = (
      <>
        <div className="install-steps">
          <div className="install-step">
            <span className="install-step-num">1</span>
            <span>
              Tap <strong>Share</strong>{" "}
              <span className="install-step-ico" aria-hidden="true">
                ⬆
              </span>{" "}
              in Safari&apos;s bottom bar
            </span>
          </div>
          <div className="install-step">
            <span className="install-step-num">2</span>
            <span>
              Choose <strong>Add to Home Screen</strong>
            </span>
          </div>
        </div>
        {insecure && (
          <div className="install-hint">
            Microphone recording in Voices requires HTTPS — try{" "}
            <code>tailscale serve</code> or <code>./start.sh --https</code>.
          </div>
        )}
      </>
    );
  } else if (insecure) {
    title = "Use as an app on your phone";
    body = (
      <>
        Browser 1-tap install and microphone recording require HTTPS over LAN.
        You can still pin a shortcut now:
        <div className="install-steps">
          <div className="install-step">
            <span className="install-step-num">1</span>
            <span>
              Tap your browser menu{" "}
              <span className="install-step-ico" aria-hidden="true">
                ⋮
              </span>{" "}
              → <strong>Add to Home screen</strong>
            </span>
          </div>
        </div>
        <div className="install-hint">
          For full install + mic + notifications, switch the server to HTTPS or
          Tailscale — see the setup guide.
        </div>
      </>
    );
    primary = {
      label: "Setup guide (System)",
      onClick: () => navigate("/system"),
    };
  } else {
    // Secure context but no native prompt yet (e.g. Firefox/Safari desktop,
    // or Chromium hasn't offered the prompt yet): generic instructions.
    title = "Add Qwen3-TTS Studio to your home screen";
    body = (
      <>
        Use your browser&apos;s <strong>Add to Home screen</strong> option to
        launch it full-screen like a native app.
      </>
    );
  }

  return (
    <div className="install-sheet" role="dialog" aria-label={title}>
      <button
        type="button"
        className="install-close"
        aria-label="Dismiss install prompt"
        onClick={pwa.dismiss}
      >
        ✕
      </button>
      <div className="install-icon" aria-hidden="true">
        Q3
      </div>
      <div className="install-body">
        <div className="install-title">{title}</div>
        <div className="install-copy">{body}</div>
        <div className="install-actions">
          {primary && (
            <button type="button" className="btn btn-primary btn-sm" onClick={primary.onClick}>
              {primary.label}
            </button>
          )}
          <button type="button" className="btn btn-ghost btn-sm" onClick={pwa.dismiss}>
            {native ? "Not now" : "Got it"}
          </button>
          {!native && !insecure && !ios && (
            <Link className="btn btn-ghost btn-sm" to="/system" onClick={pwa.dismiss}>
              System page
            </Link>
          )}
        </div>
      </div>
    </div>
  );
}
