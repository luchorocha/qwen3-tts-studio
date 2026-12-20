// Shared reactive state for the whole app: server health, active-generation
// tracking (with completion toasts + optional Web Notifications), a single
// master audio element so playback survives tab switches, and a global
// promise-based confirmation dialog.
//
// Replaces the isolated /api/health poll that used to live in Layout.tsx.
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { apiGet } from "../api";
import type { Generation } from "../types";

export interface Health {
  status: string;
  worker_alive: boolean;
  worker_model: string | null;
  scheduler_active: boolean;
  queued_count: number;
  generating_count: number;
  active_generation_id: string | null;
  active_progress: number | null;
  active_stage: string | null;
}

export interface AudioItem {
  src: string;
  title?: string;
  subtitle?: string;
  /** Route to open when the user taps the mini-player body. */
  linkTo?: string;
}

export interface ToastAction {
  label: string;
  onClick?: () => void;
  /** Rendered as a router link inside the toast rack. */
  href?: string;
}

export interface ToastItem {
  id: string;
  kind: "info" | "success" | "error";
  title: string;
  body?: string;
  actions?: ToastAction[];
  /** ms before auto-dismiss; interactive toasts live longer. */
  timeout: number;
}

export interface ConfirmRequest {
  title: string;
  message: ReactNode;
  confirmLabel?: string;
  cancelLabel?: string;
  danger?: boolean;
}

export interface StudioState {
  health: Health | null;
  online: boolean;
  /** Generation currently tracked for the mini-bar (may be queued). */
  activeGeneration: Generation | null;
  /** Start/replace tracking (call on submit / regenerate). */
  trackGeneration: (gen: Generation) => void;

  toasts: ToastItem[];
  pushToast: (toast: Omit<ToastItem, "id" | "timeout"> & { timeout?: number }) => string;
  dismissToast: (id: string) => void;

  audio: AudioItem | null;
  playing: boolean;
  currentTime: number;
  duration: number;
  /** Play (or pause, when it is already the loaded item) a clip. */
  playAudio: (item: AudioItem) => void;
  /** Load without autoplay (e.g. finished take waiting in the mini-bar). */
  loadAudio: (item: AudioItem) => void;
  togglePlay: () => void;
  seekAudio: (seconds: number) => void;
  closeAudio: () => void;

  confirm: (request: ConfirmRequest) => Promise<boolean>;
  confirmRequest: ConfirmRequest | null;
  answerConfirm: (accepted: boolean) => void;

  notifyEnabled: boolean;
  setNotifyEnabled: (enabled: boolean) => void;
  notificationSupported: boolean;
  notificationPermission: NotificationPermission | "unsupported";
  requestNotificationPermission: () => Promise<NotificationPermission | "unsupported">;
  testNotification: () => void;
}

const StudioStateContext = createContext<StudioState | null>(null);

const NOTIFY_KEY = "qwen3-tts-notify";

function snippet(text: string, max = 70): string {
  const t = (text || "").replace(/\s+/g, " ").trim();
  return t.length > max ? `${t.slice(0, max - 1)}…` : t;
}

export function StudioStateProvider({ children }: { children: ReactNode }) {
  // ------------------------------------------------------------------ health
  const [health, setHealth] = useState<Health | null>(null);
  const [online, setOnline] = useState(true);
  const [trackedId, setTrackedId] = useState<string | null>(null);
  const [activeGeneration, setActiveGeneration] = useState<Generation | null>(null);

  // ------------------------------------------------------------------ toasts
  const [toasts, setToasts] = useState<ToastItem[]>([]);
  const toastSeq = useRef(0);
  const pushToast = useCallback((toast: Omit<ToastItem, "id" | "timeout"> & { timeout?: number }) => {
    const id = `t${++toastSeq.current}`;
    const timeout = toast.timeout ?? (toast.kind === "error" ? 10000 : 5000);
    setToasts((list) => [...list, { ...toast, id, timeout }]);
    return id;
  }, []);
  const dismissToast = useCallback((id: string) => {
    setToasts((list) => list.filter((t) => t.id !== id));
  }, []);

  // ------------------------------------------------------------------ audio
  const [audio, setAudio] = useState<AudioItem | null>(null);
  const [playing, setPlaying] = useState(false);
  const [currentTime, setCurrentTime] = useState(0);
  const [duration, setDuration] = useState(0);
  const audioElRef = useRef<HTMLAudioElement | null>(null);
  const audioItemRef = useRef<AudioItem | null>(null);
  audioItemRef.current = audio;

  const getAudio = useCallback((): HTMLAudioElement | null => {
    if (typeof Audio === "undefined") return null;
    if (!audioElRef.current) {
      const el = new Audio();
      el.preload = "metadata";
      el.addEventListener("timeupdate", () => setCurrentTime(el.currentTime));
      el.addEventListener("loadedmetadata", () => setDuration(Number.isFinite(el.duration) ? el.duration : 0));
      el.addEventListener("durationchange", () => setDuration(Number.isFinite(el.duration) ? el.duration : 0));
      el.addEventListener("play", () => setPlaying(true));
      el.addEventListener("pause", () => setPlaying(false));
      el.addEventListener("ended", () => {
        setPlaying(false);
        setCurrentTime(0);
      });
      el.addEventListener("error", () => {
        if (!el.src) return;
        setPlaying(false);
        pushToast({ kind: "error", title: "Playback failed", body: "The audio file could not be loaded." });
      });
      audioElRef.current = el;
    }
    return audioElRef.current;
  }, [pushToast]);

  const loadAudio = useCallback(
    (item: AudioItem) => {
      const el = getAudio();
      if (!el) return;
      if (audioItemRef.current?.src === item.src) {
        setAudio(item);
        return;
      }
      el.pause();
      el.src = item.src;
      el.load();
      setAudio(item);
      setCurrentTime(0);
      setDuration(0);
      setPlaying(false);
    },
    [getAudio],
  );

  const playAudio = useCallback(
    (item: AudioItem) => {
      const el = getAudio();
      if (!el) return;
      if (audioItemRef.current?.src === item.src) {
        if (el.paused) {
          el.play().catch(() => pushToast({ kind: "error", title: "Playback failed", body: item.title }));
        } else {
          el.pause();
        }
        return;
      }
      loadAudio(item);
      el.play().catch(() => pushToast({ kind: "error", title: "Playback failed", body: item.title }));
    },
    [getAudio, loadAudio, pushToast],
  );

  const togglePlay = useCallback(() => {
    const el = getAudio();
    if (!el || !audioItemRef.current) return;
    if (el.paused) el.play().catch(() => {});
    else el.pause();
  }, [getAudio]);

  const seekAudio = useCallback(
    (seconds: number) => {
      const el = getAudio();
      if (!el) return;
      el.currentTime = seconds;
      setCurrentTime(seconds);
    },
    [getAudio],
  );

  const closeAudio = useCallback(() => {
    const el = audioElRef.current;
    if (el) {
      el.pause();
      el.removeAttribute("src");
      el.load();
    }
    setAudio(null);
    setPlaying(false);
    setCurrentTime(0);
    setDuration(0);
  }, []);

  useEffect(
    () => () => {
      audioElRef.current?.pause();
      audioElRef.current = null;
    },
    [],
  );

  // ------------------------------------------------------------ notifications
  const notificationSupported = typeof window !== "undefined" && typeof window.Notification !== "undefined";
  const [notifyEnabled, setNotifyEnabledState] = useState(() => {
    try {
      return localStorage.getItem(NOTIFY_KEY) === "1";
    } catch {
      return false;
    }
  });

  const setNotifyEnabled = useCallback((enabled: boolean) => {
    setNotifyEnabledState(enabled);
    try {
      if (enabled) localStorage.setItem(NOTIFY_KEY, "1");
      else localStorage.removeItem(NOTIFY_KEY);
    } catch {
      // Storage may be disabled; keep for this session only.
    }
  }, []);

  const requestNotificationPermission = useCallback(async () => {
    if (!notificationSupported) return "unsupported" as const;
    try {
      return await Notification.requestPermission();
    } catch {
      return "denied" as const;
    }
  }, [notificationSupported]);

  const sendNotification = useCallback(
    (title: string, body: string, url?: string) => {
      if (!notifyEnabled || !notificationSupported) return;
      if (typeof Notification === "undefined" || Notification.permission !== "granted") return;
      const options: NotificationOptions = {
        body,
        icon: "/icons/icon-192.png",
        badge: "/icons/icon-192.png",
        tag: "qwen3-tts-generation",
        data: { url: url || "/" },
      };
      // Prefer the service worker channel (required by Chrome on Android).
      const maybeReg = "serviceWorker" in navigator ? navigator.serviceWorker.getRegistration() : undefined;
      if (maybeReg && typeof maybeReg.then === "function") {
        maybeReg
          .then((reg) => {
            if (reg && "showNotification" in reg) reg.showNotification(title, options);
            else new Notification(title, options);
          })
          .catch(() => {
            try {
              new Notification(title, options);
            } catch {
              // Notifications blocked; in-app toasts still cover this.
            }
          });
        return;
      }
      try {
        new Notification(title, options);
      } catch {
        // Notifications blocked; in-app toasts still cover this.
      }
    },
    [notifyEnabled, notificationSupported],
  );

  const testNotification = useCallback(() => {
    sendNotification("Qwen3-TTS Studio", "Notifications are working — you will get an alert when speech is ready.", "/system");
  }, [sendNotification]);

  // -------------------------------------------------------- generation track
  const completedRef = useRef<Set<string>>(new Set());
  // Mirror of render-time audio state for use inside long-lived callbacks.
  const audioStateRef = useRef({ playing: false });
  audioStateRef.current = { playing };

  const handleCompletion = useCallback(
    (gen: Generation) => {
      const text = snippet(gen.text);
      const href = gen.project_id ? `/dialogues/${gen.project_id}` : "/history";
      if (gen.status === "done" && gen.audio_url) {
        // Ready the clip in the mini-player (paused) unless something is
        // already playing — never interrupt the user's current playback.
        if (!audioStateRef.current.playing) {
          loadAudio({ src: gen.audio_url, title: text, linkTo: href });
        }
        pushToast({
          kind: "success",
          title: "Speech ready",
          body: text,
          timeout: 9000,
          actions: [
            { label: "Play", onClick: () => playAudio({ src: gen.audio_url!, title: text, linkTo: href }) },
            { label: "Open", href },
          ],
        });
        sendNotification("Speech ready", text, href);
      } else {
        const reason = gen.error || "The generation failed.";
        pushToast({ kind: "error", title: "Generation failed", body: `${text}\n${reason}`, timeout: 15000 });
        sendNotification("Generation failed", reason, href);
      }
    },
    [loadAudio, playAudio, pushToast, sendNotification],
  );

  useEffect(() => {
    const id = trackedId;
    if (!id) {
      setActiveGeneration(null);
      return;
    }
    let stop = false;
    let timer: number | undefined;
    const load = async () => {
      try {
        const gen = await apiGet<Generation>(`/api/generations/${id}`);
        if (stop) return;
        setActiveGeneration(gen);
        if (gen.status === "done" || gen.status === "error") {
          if (!completedRef.current.has(id)) {
            completedRef.current.add(id);
            handleCompletion(gen);
          }
          return;
        }
        timer = window.setTimeout(load, 1000);
      } catch {
        if (stop) return;
        timer = window.setTimeout(load, 3000);
      }
    };
    load();
    return () => {
      stop = true;
      if (timer !== undefined) window.clearTimeout(timer);
    };
  }, [trackedId, handleCompletion]);

  const trackGeneration = useCallback((gen: Generation) => {
    setTrackedId(gen.id);
    setActiveGeneration(gen);
  }, []);

  // --------------------------------------------------------- health polling
  useEffect(() => {
    let stopped = false;
    let timer: number | undefined;
    const busyRef = { current: false };

    const schedule = (ms: number) => {
      if (stopped) return;
      if (document.visibilityState === "hidden" && !busyRef.current) return; // pause when idle+hidden
      const delay = document.visibilityState === "hidden" ? Math.max(ms, 10000) : ms;
      timer = window.setTimeout(poll, delay);
    };

    const poll = async () => {
      try {
        const h = await apiGet<Health>("/api/health");
        if (stopped) return;
        setHealth(h);
        setOnline(true);
        const busy =
          Boolean(h.active_generation_id) ||
          (h.queued_count || 0) > 0 ||
          (h.generating_count || 0) > 0;
        busyRef.current = busy;
        schedule(busy ? 3000 : 5000);
      } catch {
        if (stopped) return;
        setOnline(false);
        busyRef.current = false;
        schedule(5000);
      }
    };

    const onVisibility = () => {
      if (document.visibilityState === "visible") {
        if (timer !== undefined) window.clearTimeout(timer);
        poll();
      }
    };

    poll();
    document.addEventListener("visibilitychange", onVisibility);
    return () => {
      stopped = true;
      if (timer !== undefined) window.clearTimeout(timer);
      document.removeEventListener("visibilitychange", onVisibility);
    };
  }, []);

  // Adopt the server's active job (e.g. queued from the laptop).
  const healthActiveId = health?.active_generation_id ?? null;
  useEffect(() => {
    if (healthActiveId && healthActiveId !== trackedId) setTrackedId(healthActiveId);
  }, [healthActiveId, trackedId]);

  // ------------------------------------------------------------ confirm sheet
  const [confirmRequest, setConfirmRequest] = useState<ConfirmRequest | null>(null);
  const confirmResolver = useRef<((accepted: boolean) => void) | null>(null);
  const confirm = useCallback(
    (request: ConfirmRequest) =>
      new Promise<boolean>((resolve) => {
        confirmResolver.current?.(false); // a new prompt supersedes the old one
        confirmResolver.current = resolve;
        setConfirmRequest(request);
      }),
    [],
  );
  const answerConfirm = useCallback((accepted: boolean) => {
    setConfirmRequest(null);
    const resolve = confirmResolver.current;
    confirmResolver.current = null;
    resolve?.(accepted);
  }, []);

  // Close the sheet on Escape while it is open.
  useEffect(() => {
    if (!confirmRequest) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") answerConfirm(false);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [confirmRequest, answerConfirm]);

  const value = useMemo<StudioState>(
    () => ({
      health,
      online,
      activeGeneration,
      trackGeneration,
      toasts,
      pushToast,
      dismissToast,
      audio,
      playing,
      currentTime,
      duration,
      playAudio,
      loadAudio,
      togglePlay,
      seekAudio,
      closeAudio,
      confirm,
      confirmRequest,
      answerConfirm,
      notifyEnabled,
      setNotifyEnabled,
      notificationSupported,
      notificationPermission:
        notificationSupported && typeof Notification !== "undefined"
          ? Notification.permission
          : "unsupported",
      requestNotificationPermission,
      testNotification,
    }),
    [
      health,
      online,
      activeGeneration,
      trackGeneration,
      toasts,
      pushToast,
      dismissToast,
      audio,
      playing,
      currentTime,
      duration,
      playAudio,
      loadAudio,
      togglePlay,
      seekAudio,
      closeAudio,
      confirm,
      confirmRequest,
      answerConfirm,
      notifyEnabled,
      setNotifyEnabled,
      notificationSupported,
      requestNotificationPermission,
      testNotification,
    ],
  );

  return <StudioStateContext.Provider value={value}>{children}</StudioStateContext.Provider>;
}

export function useStudioState(): StudioState {
  const ctx = useContext(StudioStateContext);
  if (!ctx) throw new Error("useStudioState must be used inside <StudioStateProvider>");
  return ctx;
}
