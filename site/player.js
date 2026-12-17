const audio = document.querySelector("audio");
const play = document.querySelector("#play");
const seek = document.querySelector("input");
const canvas = document.querySelector("canvas");
const ctx = canvas.getContext("2d");
const note = document.querySelector("#note");
const caption = note.textContent;
let selected = document.querySelector("[aria-pressed=true]");
let peaks = {};

function render() {
  const bars = peaks[selected.dataset.clip] || [];
  const fraction = audio.duration ? audio.currentTime / audio.duration : 0;
  seek.value = Math.round(1000 * fraction);
  const seconds = Math.floor(audio.currentTime);
  document.querySelector("output").textContent = "0:" + String(seconds).padStart(2,"0");
  seek.setAttribute("aria-valuetext", seconds + " seconds");
  canvas.width = canvas.clientWidth * devicePixelRatio;
  canvas.height = canvas.clientHeight * devicePixelRatio;
  const width = canvas.width / bars.length;
  bars.forEach((level, i) => {
    const height = Math.max(0.05, level / 100) * canvas.height;
    ctx.fillStyle = i < fraction * bars.length ? "#c6ff95" : "#c2aaff";
    ctx.fillRect(i * width, (canvas.height - height) / 2, width * .64, height);
  });
}
fetch("peaks.json").then(r => r.json()).then(data => {
  peaks = data;
  render();
}).catch(() => { audio.controls = true; });
new ResizeObserver(render).observe(canvas);
audio.ontimeupdate = render;
audio.onplay = audio.onpause = () => {
  play.classList.toggle("playing", !audio.paused);
  play.setAttribute("aria-label", audio.paused ? "Play sample" : "Pause sample");
};
function listen() {
  note.textContent = caption;
  audio.play().catch(error => {
    if (error.name !== "AbortError") note.textContent = "Playback unavailable. Try another sample.";
  });
}
play.onclick = () => audio.paused ? listen() : audio.pause();
seek.oninput = () => {
  if (audio.duration) audio.currentTime = seek.value / 1000 * audio.duration;
};
document.querySelectorAll("[data-clip]").forEach(button => {
  button.onclick = () => {
    selected.setAttribute("aria-pressed", "false");
    selected = button;
    selected.setAttribute("aria-pressed", "true");
    document.querySelector("#title").textContent = selected.textContent;
    audio.src = "audio/" + button.dataset.clip + ".wav";
    render();
    listen();
  };
});
document.querySelectorAll(".command button").forEach(button => {
  button.onclick = async () => {
    const code = button.previousElementSibling;
    try {
      await navigator.clipboard.writeText(code.textContent);
      button.textContent = "Copied!";
    } catch {
      window.getSelection().selectAllChildren(code);
      button.textContent = "Selected";
    }
    setTimeout(() => button.textContent = "Copy", 2000);
  };
});
