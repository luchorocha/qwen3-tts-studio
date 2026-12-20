// PWA plumbing: install-prompt capture, service-worker registration and
// environment detection.
//
// The `beforeinstallprompt` listener is attached at module load (before
// `createRoot` renders) so the browser event is never lost while React
// initializes. Everything degrades gracefully on insecure LAN origins where
// `navigator.serviceWorker`, `Notification` and `mediaDevices` do not exist.
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from "react";

/** Chromium's deferred install prompt (not in the standard TS DOM lib). */
export interface BeforeInstallPromptEvent extends Event {
  prompt: () => Promise<void>;
  userChoice: Promise<{ outcome: "accepted" | "dismissed"; platform?: string }>;
}

const DISMISS_KEY = "qwen3-tts-install-dismissed";

// --------------------------------------------------------------------------- #
// Module-load capture (runs before React renders)
// --------------------------------------------------------------------------- #
type Listener = () => void;
const listeners = new Set<Listener>();
function emit() {
  listeners.forEach((l) => l());
}
function subscribe(l: Listener) {
  listeners.add(l);
  return () => {
    listeners.delete(l);
  };
}

let deferredPrompt: BeforeInstallPromptEvent | null = null;
let installed = false;

function onBeforeInstallPrompt(event: Event) {
  // Suppress Chromium's own mini-infobar; we render our own sheet.
  event.preventDefault();
  deferredPrompt = event as BeforeInstallPromptEvent;
  emit();
}

function onAppInstalled() {
  installed = true;
  deferredPrompt = null;
  try {
    localStorage.removeItem(DISMISS_KEY);
  } catch {
    // Storage may be disabled.
  }
  emit();
}

if (typeof window !== "undefined") {
  window.addEventListener("beforeinstallprompt", onBeforeInstallPrompt);
  window.addEventListener("appinstalled", onAppInstalled);
}

// --------------------------------------------------------------------------- #
// Environment detection
// --------------------------------------------------------------------------- #
function detectIos(): boolean {
  const ua = navigator.userAgent || "";
  if (/iPad|iPhone|iPod/.test(ua)) return true;
  // iPadOS 13+ reports itself as macOS but is touch-capable.
  const nav = navigator as Navigator & { platform?: string; maxTouchPoints?: number };
  return nav.platform === "MacIntel" && (nav.maxTouchPoints || 0) > 1;
}

function detectSafari(): boolean {
  const ua = navigator.userAgent || "";
  return /Safari/.test(ua) && !/CriOS|FxiOS|EdgiOS|Chrome|Chromium|Android/.test(ua);
}

function detectStandalone(): boolean {
  try {
    if (window.matchMedia("(display-mode: standalone)").matches) return true;
  } catch {
    // matchMedia may be unavailable in odd webviews.
  }
  return (navigator as Navigator & { standalone?: boolean }).standalone === true;
}

// --------------------------------------------------------------------------- #
// Service worker registration + update flow
// --------------------------------------------------------------------------- #
let swRegistration: ServiceWorkerRegistration | null = null;
let swUpdateAvailable = false;
let reloadOnControl = false;

function notifySw() {
  emit();
}

function registerServiceWorker() {
  if (typeof navigator === "undefined" || !("serviceWorker" in navigator)) return;
  if (!window.isSecureContext) return; // plain-HTTP LAN: SW is blocked by design

  navigator.serviceWorker
    .register("/sw.js", { scope: "/" })
    .then((reg) => {
      swRegistration = reg;
      if (reg.waiting && navigator.serviceWorker.controller) {
        swUpdateAvailable = true;
        notifySw();
      }
      reg.addEventListener("updatefound", () => {
        const installing = reg.installing;
        if (!installing) return;
        installing.addEventListener("statechange", () => {
          if (installing.state === "installed" && navigator.serviceWorker.controller) {
            swUpdateAvailable = true;
            notifySw();
          }
        });
      });
      // Refresh the registration periodically so a rebuilt frontend is picked up.
      setInterval(() => {
        reg.update().catch(() => {});
      }, 60 * 60 * 1000);
    })
    .catch(() => {
      // Registration failed (e.g. dev server without HTTPS on a LAN IP).
    });

  navigator.serviceWorker.addEventListener("controllerchange", () => {
    if (!reloadOnControl) return;
    reloadOnControl = false;
    window.location.reload();
  });
}

if (typeof window !== "undefined") {
  registerServiceWorker();
}

// --------------------------------------------------------------------------- #
// React context
// --------------------------------------------------------------------------- #
export interface PwaState {
  /** Chromium's native install prompt is available (HTTPS/localhost). */
  canNativeInstall: boolean;
  /** Running as an installed app (home screen / dock). */
  isStandalone: boolean;
  isIos: boolean;
  isSafari: boolean;
  /** Secure context: HTTPS or localhost (mic + notifications + SW allowed). */
  isSecureContext: boolean;
  /** User dismissed the first-visit sheet (persisted). */
  dismissed: boolean;
  /** Sheet forced open (e.g. from the System page). */
  forceOpen: boolean;
  /** A rebuilt app shell is waiting to take over. */
  swUpdateAvailable: boolean;
  notificationSupported: boolean;
  notificationPermission: NotificationPermission | "unsupported";
  /** Open the sheet regardless of the dismissal flag (System page button). */
  openInstallPrompt: () => void;
  closeInstallPrompt: () => void;
  /** Run the native prompt; resolves with the user's choice. */
  triggerInstall: () => Promise<"accepted" | "dismissed" | "unavailable">;
  /** Dismiss + persist so it does not reappear next visit. */
  dismiss: () => void;
  /** Activate the waiting service worker (applies the update). */
  applySwUpdate: () => void;
}

const PwaContext = createContext<PwaState | null>(null);

export function PwaProvider({ children }: { children: ReactNode }) {
  const [, setTick] = useState(0);
  const [dismissed, setDismissed] = useState(() => {
    try {
      return localStorage.getItem(DISMISS_KEY) !== null;
    } catch {
      return false;
    }
  });
  const [forceOpen, setForceOpen] = useState(false);
  const [isStandalone, setIsStandalone] = useState(() => detectStandalone());

  // Re-render when module-level PWA events fire.
  useEffect(() => subscribe(() => setTick((t) => t + 1)), []);

  // Standalone can change when the app is installed while open.
  useEffect(() => {
    const handler = () => setIsStandalone(detectStandalone());
    window.addEventListener("appinstalled", handler);
    try {
      const mq = window.matchMedia("(display-mode: standalone)");
      mq.addEventListener?.("change", handler);
      return () => {
        window.removeEventListener("appinstalled", handler);
        mq.removeEventListener?.("change", handler);
      };
    } catch {
      return () => window.removeEventListener("appinstalled", handler);
    }
  }, []);

  const isIos = useMemo(() => detectIos(), []);
  const isSafari = useMemo(() => detectSafari(), []);
  const isSecureContext = typeof window.isSecureContext === "boolean" ? window.isSecureContext : true;
  const notificationSupported = typeof window.Notification !== "undefined";

  const dismiss = useCallback(() => {
    setDismissed(true);
    setForceOpen(false);
    try {
      localStorage.setItem(DISMISS_KEY, JSON.stringify({ at: Date.now() }));
    } catch {
      // Keep the choice for this session only.
    }
  }, []);

  const openInstallPrompt = useCallback(() => {
    setForceOpen(true);
  }, []);

  const closeInstallPrompt = useCallback(() => {
    setForceOpen(false);
  }, []);

  const triggerInstall = useCallback(async () => {
    if (!deferredPrompt) return "unavailable" as const;
    try {
      await deferredPrompt.prompt();
      const choice = await deferredPrompt.userChoice;
      if (choice.outcome === "accepted") {
        deferredPrompt = null;
        emit();
        return "accepted" as const;
      }
      return "dismissed" as const;
    } catch {
      return "unavailable" as const;
    }
  }, []);

  const applySwUpdate = useCallback(() => {
    const waiting = swRegistration?.waiting;
    if (!waiting) {
      window.location.reload();
      return;
    }
    reloadOnControl = true;
    waiting.postMessage({ type: "SKIP_WAITING" });
  }, []);

  const value: PwaState = {
    canNativeInstall: deferredPrompt !== null && !installed && !isStandalone,
    isStandalone,
    isIos,
    isSafari,
    isSecureContext,
    dismissed,
    forceOpen,
    swUpdateAvailable,
    notificationSupported,
    notificationPermission:
      typeof window.Notification !== "undefined" ? Notification.permission : "unsupported",
    openInstallPrompt,
    closeInstallPrompt,
    triggerInstall,
    dismiss,
    applySwUpdate,
  };

  return <PwaContext.Provider value={value}>{children}</PwaContext.Provider>;
}

export function usePwa(): PwaState {
  const ctx = useContext(PwaContext);
  if (!ctx) throw new Error("usePwa must be used inside <PwaProvider>");
  return ctx;
}
