import { useEffect, useState } from "react";
import { apiGet, apiPost, errorMessage } from "../api";
import { formatMs, Notice, Spinner } from "../components/Common";
import type { ModelInfo } from "../types";

interface SystemStatus {
  system: {
    platform: string;
    python: string;
    cpu_count: number;
    threads_configured: number;
    device_configured: string;
    cpu_percent: number;
    ram_total_mb: number;
    ram_used_mb: number;
    ram_available_mb: number;
    ram_percent: number;
    disk_free_gb: number;
    disk_total_gb: number;
    data_dir_mb: number;
    models_dir: string;
  };
  worker: Record<string, any>;
  queue: { counts: Record<string, number>; active_generation_id: string | null; active_progress: number | null; active_stage: string | null };
  models: ModelInfo[];
}

function mbToGb(mb: number): string {
  return `${(mb / 1024).toFixed(1)} GB`;
}

export default function System() {
  const [status, setStatus] = useState<SystemStatus | null>(null);
  const [logLines, setLogLines] = useState<string[]>([]);
  const [showLog, setShowLog] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState("");

  const refresh = async () => {
    try {
      const s = await apiGet<SystemStatus>("/api/system/status");
      setStatus(s);
    } catch (e) {
      setError(errorMessage(e));
    }
  };

  const refreshLog = async () => {
    try {
      const data = await apiGet<{ lines: string[] }>("/api/system/worker-log?lines=80");
      setLogLines(data.lines);
    } catch {
      /* ignore */
    }
  };

  useEffect(() => {
    refresh();
    const t = setInterval(refresh, 3000);
    return () => clearInterval(t);
  }, []);

  useEffect(() => {
    if (showLog) refreshLog();
  }, [showLog]);

  const modelAction = async (modelId: string, action: "load" | "unload") => {
    setError("");
    setNotice("");
    setBusy(`${action}:${modelId}`);
    try {
      const res = await apiPost<{ ok: boolean; worker: any }>("/api/system/load-model", { model_id: modelId, action });
      if (action === "load") {
        setNotice(`Loaded ${modelId} in ${formatMs(res.worker?.load_ms ?? 0)} (device ${res.worker?.device ?? "?"}, peak RSS ${res.worker?.peak_rss_mb ?? "?"} MB). It stays in RAM until another model is requested.`);
      } else {
        setNotice("Model unloaded from the worker.");
      }
      await refresh();
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setBusy("");
    }
  };

  if (!status) {
    return <div className="page">{error ? <Notice kind="error">{error}</Notice> : <Spinner label="Loading system status…" />}</div>;
  }

  const { system, worker, queue, models } = status;
  const workerAlive = !!worker.alive;
  const loadedModel = worker.loaded_model as string | null;
  const queued = queue.counts.queued || 0;
  const generating = queue.counts.generating || 0;
  const busyQueue = queued + generating > 0;

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h1>System</h1>
          <p className="sub">Local resource usage, worker state, and model management.</p>
        </div>
        <button className="btn btn-secondary btn-sm" onClick={refresh}>Refresh</button>
      </div>

      {error && <Notice kind="error">{error}</Notice>}
      {notice && <Notice kind="success">{notice}</Notice>}
      {worker.warning && <Notice kind="warn" title="Worker note:">{worker.warning}</Notice>}

      <div className="sys-grid">
        <section className="card">
          <h2>Machine</h2>
          <div className="kv-list">
            <div><span>Platform</span><strong>{system.platform}</strong></div>
            <div><span>Python</span><strong>{system.python}</strong></div>
            <div><span>CPU threads (configured)</span><strong>{system.threads_configured} / {system.cpu_count} logical CPUs</strong></div>
            <div><span>CPU usage (sampled)</span><strong>{system.cpu_percent.toFixed(1)}%</strong></div>
            <div><span>Device requested</span><strong>{system.device_configured}</strong></div>
            <div><span>RAM</span><strong>{mbToGb(system.ram_used_mb)} used / {mbToGb(system.ram_total_mb)} total ({system.ram_percent.toFixed(0)}%) · {mbToGb(system.ram_available_mb)} available</strong></div>
            <div><span>Disk free</span><strong>{system.disk_free_gb} GB of {system.disk_total_gb} GB</strong></div>
            <div><span>App data size</span><strong>{system.data_dir_mb} MB</strong></div>
            <div><span>Models directory</span><strong className="mono small">{system.models_dir}</strong></div>
          </div>
          <div className="ram-bar">
            <div className="ram-fill" style={{ width: `${Math.min(100, system.ram_percent)}%` }} />
          </div>
          <p className="dim small">
            Override threads with <span className="mono">QWEN_TTS_THREADS</span> before starting. On this laptop's
            Ryzen 7 7730U, 8 threads was slightly faster than 16 in benchmarks — both work. CPU inference is the
            tested path because official PyTorch ROCm wheels do not support gfx90c.
          </p>
        </section>

        <section className="card">
          <h2>Worker & queue</h2>
          <div className="kv-list">
            <div><span>Worker process</span><strong>{workerAlive ? <span className="success-text">alive (pid {worker.pid})</span> : <span className="error-text">not running</span>}</strong></div>
            <div><span>Loaded model</span><strong className="mono">{loadedModel || "none — loaded on demand"}</strong></div>
            <div><span>Device / dtype</span><strong>{worker.device || "—"} / {worker.dtype || "—"}</strong></div>
            <div><span>Torch</span><strong>{worker.torch_version || "not imported yet"}{worker.hip_version ? ` (HIP ${worker.hip_version})` : ""}</strong></div>
            <div><span>Worker RSS / peak</span><strong>{worker.rss_mb ?? 0} MB / {worker.peak_rss_mb ?? 0} MB</strong></div>
            <div><span>Queue</span><strong>{queued} queued · {generating} generating · {queue.counts.done || 0} done · {queue.counts.error || 0} error</strong></div>
            <div><span>Active job</span><strong className="mono small">{queue.active_generation_id || "—"}{queue.active_stage ? ` (${queue.active_stage})` : ""}</strong></div>
          </div>
          <Notice kind="info">
            One model is loaded at a time and one job runs at a time. Switching between Base (cloning) and
            CustomVoice (presets) unloads the current model first to protect RAM.
          </Notice>
        </section>
      </div>

      <section className="card">
        <h2>Models</h2>
        <p className="dim small">
          Model weights live outside the repository in <span className="mono">{system.models_dir}</span> and run fully
          offline. Download or verify them with <span className="mono">scripts/download_models.py --all-models</span>.
        </p>
        <div className="model-grid">
          {models.map((m) => {
            const isLoaded = loadedModel === m.id;
            const isBusy = busy.endsWith(`:${m.id}`);
            return (
              <div className={`model-card ${isLoaded ? "model-loaded" : ""}`} key={m.id}>
                <div className="card-head-row">
                  <h3>{m.label}</h3>
                  {isLoaded ? <span className="badge badge-ok">loaded in RAM</span> : m.installed ? <span className="badge badge-accent">installed</span> : <span className="badge badge-warn">not installed</span>}
                </div>
                <p className="small">{m.description}</p>
                <div className="model-facts small">
                  <span>Size {m.size}</span>
                  <span>~{mbToGb(m.approx_download_mb * 1024)} download</span>
                  <span>~{m.approx_ram_gb} GB RAM</span>
                  <span>RTF ~{m.approx_rtf}×</span>
                  <span>{m.supports_clone ? "voice cloning" : "no cloning"}</span>
                  <span>{m.supports_instruct ? "real instructions" : "no instruction channel"}</span>
                </div>
                <div className="dim small mono">{m.id}</div>
                {!m.installed && (
                  <div className="cmd-box">
                    <span className="dim small">Download with:</span>
                    <code>scripts/download_models.py --models {m.id}</code>
                  </div>
                )}
                <div className="actions-row">
                  {isLoaded ? (
                    <button className="btn btn-secondary btn-sm" onClick={() => modelAction(m.id, "unload")} disabled={busy !== "" || busyQueue}>
                      {isBusy ? "Unloading…" : "Unload"}
                    </button>
                  ) : (
                    <button className="btn btn-primary btn-sm" onClick={() => modelAction(m.id, "load")} disabled={!m.installed || busy !== "" || busyQueue}>
                      {isBusy ? "Loading into RAM…" : "Load into RAM"}
                    </button>
                  )}
                  {busyQueue && <span className="dim small">Wait for the queue to finish before changing models.</span>}
                </div>
              </div>
            );
          })}
        </div>
      </section>

      <section className="card">
        <div className="card-head-row">
          <h2>Worker log</h2>
          <div className="actions-row">
            <button className="btn btn-secondary btn-sm" onClick={() => { setShowLog((v) => !v); if (!showLog) refreshLog(); }}>
              {showLog ? "Hide" : "Show last 80 lines"}
            </button>
            {showLog && <button className="btn btn-ghost btn-sm" onClick={refreshLog}>Reload</button>}
          </div>
        </div>
        {showLog && (
          logLines.length ? (
            <pre className="pre log-pre">{logLines.join("\n")}</pre>
          ) : (
            <div className="dim small">No log output yet.</div>
          )
        )}
      </section>
    </div>
  );
}
