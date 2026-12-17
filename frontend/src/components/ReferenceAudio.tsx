import { useEffect, useRef, useState } from "react";

type Props = {
  file: File | null;
  onChange: (file: File | null) => void;
  onActive: (active: boolean) => void;
  disabled: boolean;
};

export default function ReferenceAudio({ file, onChange, onActive, disabled }: Props) {
  const [active, setActive] = useState(false);
  const [seconds, setSeconds] = useState<number | null>(null);
  const [error, setError] = useState("");
  const [preview, setPreview] = useState("");
  const recorder = useRef<MediaRecorder | null>(null);

  useEffect(() => {
    if (!file) return;
    const url = URL.createObjectURL(file);
    setPreview(url);
    return () => URL.revokeObjectURL(url);
  }, [file]);

  useEffect(() => {
    if (!active) return;
    onActive(true);
    let cancelled = false;
    let stream: MediaStream | undefined;
    let timer: number | undefined;
    const release = () => {
      window.clearInterval(timer);
      stream?.getTracks().forEach(track => track.stop());
    };
    const fail = (message: string) => {
      if (cancelled) return;
      cancelled = true;
      release();
      setError(message);
      setActive(false);
    };

    async function record() {
      try {
        if (!navigator.mediaDevices?.getUserMedia || !window.MediaRecorder) {
          fail("Recording requires a supported browser on localhost or HTTPS. You can upload a file instead.");
          return;
        }
        stream = await navigator.mediaDevices.getUserMedia({ audio: true });
        if (cancelled) return release();
        const mic = new MediaRecorder(stream);
        recorder.current = mic;
        const chunks: Blob[] = [];
        mic.ondataavailable = event => {
          if (event.data.size) chunks.push(event.data);
        };
        mic.onerror = () => fail("Recording failed. Check your microphone and try again.");
        mic.onstop = () => {
          if (cancelled) return;
          release();
          if (!chunks.length || performance.now() - start < 1000) {
            fail("Record at least one second of speech.");
            return;
          }
          const type = chunks[0].type || mic.mimeType;
          const ext = type.includes("mp4") ? "m4a" : type.includes("ogg") ? "ogg" : "webm";
          onChange(new File(chunks, "recording." + ext, { type }));
          setActive(false);
        };
        mic.start();
        const start = performance.now();
        setSeconds(0);
        timer = window.setInterval(() => {
          const elapsed = Math.floor((performance.now() - start) / 1000);
          setSeconds(elapsed);
          if (elapsed >= 60 && mic.state === "recording") mic.stop();
        }, 200);
      } catch (err) {
        fail(err instanceof DOMException && err.name === "NotAllowedError"
          ? "Microphone access denied. Allow it in your browser settings or upload a file."
          : "Could not start recording. Check that your microphone is connected and available.");
      }
    }
    record();
    return () => {
      cancelled = true;
      release();
      recorder.current = null;
      onActive(false);
    };
  }, [active, onActive, onChange]);

  return (
    <div className="field span-2 reference-audio">
      <span>Reference audio · Speak clearly for 3–15 seconds</span>
      <div className="actions-row">
        {active ? <>
          {seconds !== null && <button type="button" className="btn btn-danger" onClick={() => {
            if (recorder.current?.state === "recording") recorder.current.stop();
          }}>Stop recording</button>}
          <span role="status">{seconds === null ? "Waiting for microphone permission…" : `Recording · ${seconds} / 60 s`}</span>
          <button type="button" className="btn btn-ghost" onClick={() => setActive(false)}>Cancel</button>
        </> : file ? <>
          <audio controls src={preview} aria-label="Reference preview" />
          <span className="dim">{file.name}</span>
          <button type="button" disabled={disabled} className="btn btn-secondary" onClick={() => onChange(null)}>Remove</button>
        </> : <>
          <button type="button" disabled={disabled} className="btn btn-secondary" onClick={() => {
            setError("");
            setSeconds(null);
            setActive(true);
          }}>Record voice</button>
          <span className="dim">or</span>
          <input type="file" aria-label="Upload reference audio" disabled={disabled}
            accept="audio/*,.wav,.mp3,.m4a,.flac,.ogg,.webm,.aac,.opus"
            onChange={e => { setError(""); onChange(e.target.files?.[0] || null); }} />
        </>}
      </div>
      {error && <div className="notice notice-error" role="alert">{error}</div>}
    </div>
  );
}
