const statusEl = document.getElementById("status");
const modeEl = document.getElementById("mode");
const toggleBtn = document.getElementById("toggle");

let currentState = { enabled: false, mode: "socks5" };

function render(state) {
  currentState = state;
  modeEl.value = state.mode || "socks5";
  if (state.enabled) {
    const port = state.mode === "http" ? "8118" : "9050";
    statusEl.textContent = `ON — Routed via 127.0.0.1:${port}`;
    statusEl.className = "status on";
    toggleBtn.textContent = "DISABLE TOR PROXY";
    toggleBtn.className = "on";
  } else {
    statusEl.textContent = "OFF — Direct Connection";
    statusEl.className = "status";
    toggleBtn.textContent = "ENABLE TOR PROXY";
    toggleBtn.className = "";
  }
}

chrome.runtime.sendMessage({ type: "GET_STATE" }, (state) => {
  if (state) render(state);
});

toggleBtn.addEventListener("click", () => {
  chrome.runtime.sendMessage(
    { type: "SET_STATE", enabled: !currentState.enabled, mode: modeEl.value },
    (next) => {
      if (next) render(next);
    }
  );
});

modeEl.addEventListener("change", () => {
  chrome.runtime.sendMessage(
    { type: "SET_STATE", enabled: currentState.enabled, mode: modeEl.value },
    (next) => {
      if (next) render(next);
    }
  );
});
