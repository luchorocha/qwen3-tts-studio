// Transient in-app toast rack (bottom-right on desktop, above the mini-bar
// and bottom nav on mobile).
import { useEffect } from "react";
import { Link } from "react-router-dom";
import { useStudioState, type ToastItem } from "../context/StudioStateContext";

function Toast({ toast, onDismiss }: { toast: ToastItem; onDismiss: () => void }) {
  useEffect(() => {
    if (toast.timeout <= 0) return;
    const t = window.setTimeout(onDismiss, toast.timeout);
    return () => window.clearTimeout(t);
  }, [toast.id, toast.timeout, onDismiss]);

  return (
    <div className={`toast toast-${toast.kind}`} role="status">
      <button type="button" className="toast-close" aria-label="Dismiss" onClick={onDismiss}>
        ✕
      </button>
      <div className="toast-title">{toast.title}</div>
      {toast.body && <div className="toast-body">{toast.body}</div>}
      {toast.actions && toast.actions.length > 0 && (
        <div className="toast-actions">
          {toast.actions.map((a, i) =>
            a.href ? (
              <Link key={i} className="btn btn-ghost btn-sm" to={a.href} onClick={onDismiss}>
                {a.label}
              </Link>
            ) : (
              <button
                key={i}
                type="button"
                className="btn btn-ghost btn-sm"
                onClick={() => {
                  a.onClick?.();
                  onDismiss();
                }}
              >
                {a.label}
              </button>
            ),
          )}
        </div>
      )}
    </div>
  );
}

export default function ToastRack() {
  const { toasts, dismissToast } = useStudioState();
  if (toasts.length === 0) return null;
  return (
    <div className="toast-rack" aria-live="polite">
      {toasts.map((t) => (
        <Toast key={t.id} toast={t} onDismiss={() => dismissToast(t.id)} />
      ))}
    </div>
  );
}
