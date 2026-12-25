// Route drawing: You -> Entry -> Middle -> Exit -> Internet.
// The line fills with Tor's real bootstrap progress. Hop heights are illustrative.
(function () {
  const NS = "http://www.w3.org/2000/svg";
  const MID = 68;
  const XS = [22, 156, 290, 424, 558];
  const LABELS = ["You", "Entry", "Middle", "Exit", "Internet"];
  const PACKETS = 3;
  const still = matchMedia("(prefers-reduced-motion: reduce)");

  const svg = document.getElementById("route");
  const el = (tag, attrs, parent) => {
    const node = document.createElementNS(NS, tag);
    for (const k in attrs) node.setAttribute(k, attrs[k]);
    parent.appendChild(node);
    return node;
  };

  const track = el("path", { class: "track" }, svg);
  const live = el("path", { class: "live" }, svg);
  const direct = el("text", { class: "direct", x: 290, y: MID - 16 }, svg);
  direct.textContent = "Direct connection";
  const packets = Array.from({ length: PACKETS }, () => el("circle", { class: "packet", r: 3.2, opacity: 0 }, svg));
  const groups = XS.map((_x, i) => {
    const g = el("g", {}, svg);
    const dot = el("g", {}, g);
    el("circle", { class: "node", r: 11 }, dot);
    el("circle", { class: "core", r: 3.5 }, dot);
    const label = el("text", { y: 32 }, g);
    label.textContent = LABELS[i];
    return { g, dot, label };
  });

  const spring = (v) => ({ v, vel: 0, to: v });
  const dy = XS.map(() => spring(0));
  const show = XS.map((_x, i) => spring(i === 0 || i === 4 ? 1 : 0));
  const draw = spring(0);
  const flow = spring(0);

  let mode = "direct";
  let shape = [0, 0, 0, 0, 0];
  let raf = 0;
  let last = 0;
  let clock = 0;
  let nextShuffle = 0;

  function reshape() {
    const sign = Math.random() < 0.5 ? 1 : -1;
    const r = () => 24 + Math.random() * 14;
    shape = [0, sign * r(), -sign * r(), sign * r(), 0];
  }

  function step(s, dt, k, c) {
    if (still.matches) { s.v = s.to; s.vel = 0; return false; }
    s.vel += (k * (s.to - s.v) - c * s.vel) * dt;
    s.v += s.vel * dt;
    if (Math.abs(s.to - s.v) < 0.002 && Math.abs(s.vel) < 0.01) { s.v = s.to; s.vel = 0; return false; }
    return true;
  }

  function pathFor() {
    let d = `M${XS[0]} ${MID + dy[0].v}`;
    for (let i = 1; i < XS.length; i++) {
      const mx = (XS[i - 1] + XS[i]) / 2;
      d += ` C${mx} ${MID + dy[i - 1].v} ${mx} ${MID + dy[i].v} ${XS[i]} ${MID + dy[i].v}`;
    }
    return d;
  }

  function paint() {
    const d = pathFor();
    track.setAttribute("d", d);
    live.setAttribute("d", d);
    const len = live.getTotalLength();
    const drawn = Math.max(0, Math.min(1, draw.v));
    live.style.strokeDasharray = `${len} ${len}`;
    live.style.strokeDashoffset = String(len * (1 - drawn));
    live.style.visibility = drawn < 0.004 ? "hidden" : "visible";

    XS.forEach((x, i) => {
      const s = Math.max(0, show[i].v);
      groups[i].g.setAttribute("transform", `translate(${x} ${MID + dy[i].v})`);
      groups[i].dot.setAttribute("transform", `scale(${s})`);
      groups[i].label.setAttribute("opacity", String(Math.min(1, s)));
      groups[i].g.classList.toggle("on", mode !== "direct" && drawn >= (x - XS[0]) / (XS[4] - XS[0]) - 0.02);
    });

    packets.forEach((p, i) => {
      const t = (clock * 0.22 + i / PACKETS) % 1;
      const pt = live.getPointAtLength(t * len);
      p.setAttribute("cx", pt.x);
      p.setAttribute("cy", pt.y);
      p.setAttribute("opacity", String(t > drawn ? 0 : Math.max(0, flow.v) * Math.min(1, Math.sin(Math.PI * t) * 4)));
    });
  }

  function frame(now) {
    raf = 0;
    const dt = Math.min(0.1, Math.max(0, (now - last) / 1000));
    last = now;
    clock += dt;

    if (mode === "searching" && !still.matches && now > nextShuffle) {
      reshape();
      nextShuffle = now + 620;
      aim();
    }

    // Fixed small steps keep the springs stable and on time when frames are slow.
    let moving = false;
    const steps = Math.max(1, Math.ceil(dt / 0.008));
    for (let n = 0; n < steps; n++) {
      moving = false;
      for (const s of dy) moving = step(s, dt / steps, 110, 13) || moving;
      for (const s of show) moving = step(s, dt / steps, 190, 17) || moving;
      moving = step(draw, dt / steps, 38, 12.5) || moving;
      moving = step(flow, dt / steps, 40, 13) || moving;
    }
    paint();

    const alive = !still.matches && (mode === "searching" || flow.v > 0.001);
    if ((moving || alive) && !document.hidden) wake();
  }

  function wake() {
    if (raf) return;
    if (performance.now() - last > 200) last = performance.now();
    raf = requestAnimationFrame(frame);
  }

  function aim() {
    for (let i = 1; i < 4; i++) {
      const at = (XS[i] - XS[0]) / (XS[4] - XS[0]);
      const visible = mode !== "direct" && draw.to >= at - 0.06;
      show[i].to = visible ? 1 : 0;
      dy[i].to = visible ? shape[i] : 0;
    }
  }

  // mode: direct | building | live | searching
  window.setRoute = function (next, progress, exitCode) {
    if (next !== mode) {
      if (mode === "direct") reshape();
      mode = next;
      nextShuffle = 0;
      direct.style.opacity = mode === "direct" ? "1" : "0";
    }
    draw.to = mode === "direct" ? 0 : mode === "building" ? Math.max(0.03, progress) : 1;
    flow.to = mode === "live" ? 1 : 0;
    const exit = exitCode ? `Exit, ${exitCode}` : "Exit";
    if (groups[3].label.textContent !== exit) groups[3].label.textContent = exit;
    svg.setAttribute("aria-label", mode === "direct"
      ? "Route: you connect directly to the internet"
      : `Route: you, entry relay, middle relay, exit relay${exitCode ? " in " + exitCode : ""}, internet`);
    aim();
    wake();
  };

  document.addEventListener("visibilitychange", () => { if (!document.hidden) wake(); });
  still.addEventListener("change", wake);
  paint();
})();
