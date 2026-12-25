const DEFAULT_STATE = {
  enabled: false,
  mode: "socks5", // "socks5" (127.0.0.1:9050) or "http" (127.0.0.1:8118)
};

function buildProxyConfig(state) {
  if (!state.enabled) {
    return { mode: "system" };
  }
  const isSocks = state.mode === "socks5";
  return {
    mode: "fixed_servers",
    rules: {
      singleProxy: {
        scheme: isSocks ? "socks5" : "http",
        host: "127.0.0.1",
        port: isSocks ? 9050 : 8118,
      },
      bypassList: ["localhost", "127.0.0.1", "<local>"],
    },
  };
}

function applyState(state, cb) {
  const cfg = buildProxyConfig(state);
  chrome.proxy.settings.set({ value: cfg, scope: "regular" }, () => {
    chrome.action.setBadgeText({ text: state.enabled ? "ON" : "" });
    chrome.action.setBadgeBackgroundColor({ color: state.enabled ? "#16a34a" : "#64748b" });
    if (cb) cb(cfg);
  });
}

chrome.runtime.onInstalled.addListener(() => {
  chrome.storage.local.get(DEFAULT_STATE, (state) => {
    applyState(state);
  });
});

chrome.runtime.onStartup.addListener(() => {
  chrome.storage.local.get(DEFAULT_STATE, (state) => {
    applyState(state);
  });
});

chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
  if (msg.type === "GET_STATE") {
    chrome.storage.local.get(DEFAULT_STATE, (state) => sendResponse(state));
    return true;
  }
  if (msg.type === "SET_STATE") {
    const next = {
      enabled: Boolean(msg.enabled),
      mode: msg.mode === "http" ? "http" : "socks5",
    };
    chrome.storage.local.set(next, () => {
      applyState(next, () => sendResponse(next));
    });
    return true;
  }
});
