"use strict";

// All text is inserted with textContent: device names are untrusted input.
const $ = (id) => document.getElementById(id);
const SUGGESTIONS = [
  "How much RAM do I have?", "Can I add more RAM, and how much?", "Is my SSD NVMe?",
  "And what about the GPU?", "How healthy is my battery?", "How much disk space is free?",
];
let sessionId = "";
let generation = 0; // replies from before "New chat" are ignored

function el(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}

function fill(id, lines, tool) {
  const nodes = lines.filter(Boolean).map((line) => el("p", line));
  if (!nodes.length) nodes.push(el("p", `Unknown${tool.note ? `: ${tool.note}` : ""}`, "muted"));
  $(id).replaceChildren(...nodes);
}

function renderMemory({ get_memory_usage: usage, get_memory_slots: slots }) {
  const modules = slots.data.modules || [];
  $("slots").replaceChildren(...modules.map((m, i) => {
    const row = el("div", undefined, m.size ? "slot filled" : "slot");
    row.append(el("span", m.locator || `Slot ${i + 1}`),
               el("span", m.size ? [m.size, m.type].filter(Boolean).join(" ") : "empty"));
    return row;
  }));
  const parts = [];
  if (slots.data.maximum) parts.push(`Board maximum ${slots.data.maximum}.`);
  if (!slots.ok) parts.push(`Slot details unavailable: ${slots.note}.`);
  if (usage.ok) parts.push(`${usage.data.used} of ${usage.data.usable} usable RAM in use.`);
  $("memory-text").textContent = parts.join(" ");
  const meter = $("memory-meter");
  meter.hidden = !usage.ok;
  if (usage.ok) {
    meter.value = usage.data.used_percent;
    meter.setAttribute("aria-label", `${usage.data.used_percent}% of RAM used`);
  }
}

function renderSnapshot({ tools, engine, demo }) {
  $("engine").textContent = engine;
  $("demo-badge").hidden = !demo;

  const sys = tools.get_system_info.data;
  $("machine").textContent = [[sys.vendor, sys.model].filter(Boolean).join(" "), sys.os]
    .filter(Boolean).join(" · ") || "This machine";
  renderMemory(tools);

  const cpu = tools.get_cpu_info;
  fill("cpu", [cpu.data.model,
    [cpu.data.cores && `${cpu.data.cores} cores`, cpu.data.threads && `${cpu.data.threads} threads`,
     cpu.data.max_clock].filter(Boolean).join(" · ")], cpu);

  const disks = tools.get_storage_devices;
  fill("storage", (disks.data.drives || []).map((d) => `${d.name}: ${d.size} ${d.kind}`), disks);
  for (const v of tools.get_disk_usage.data.volumes || []) {
    if (v.mountpoint !== "/") continue;
    const meter = el("meter");
    Object.assign(meter, { min: 0, max: 100, high: 85, value: v.used_percent });
    meter.setAttribute("aria-label", `${v.used_percent}% of the root volume used`);
    $("storage").append(el("p", `/ has ${v.free} free of ${v.total}`, "muted"), meter);
  }

  const gpu = tools.get_gpu_info;
  fill("gpu", (gpu.data.gpus || []).map((g) => [g.name || g.vendor, g.vram].filter(Boolean).join(" · ")), gpu);

  const battery = tools.get_battery_info;
  fill("battery", (battery.data.batteries || []).map((b) =>
    [`${b.charge_percent ?? "?"}% · ${b.status || "status unknown"}`,
     b.health_percent && `health ${b.health_percent}%`].filter(Boolean).join(" · ")), battery);
}

async function loadSnapshot() {
  try {
    const response = await fetch("/api/snapshot");
    if (!response.ok) throw new Error(response.statusText);
    renderSnapshot(await response.json());
  } catch {
    $("engine").textContent = "Server not reachable";
    $("machine").textContent = "Start it again with: python3 -m hwqa web";
  }
}

function addMessage(kind, text) {
  const box = el("div", undefined, `msg ${kind}`);
  box.append(el("p", text));
  $("log").append(box);
  box.scrollIntoView({ block: "nearest" });
  return box;
}

function addEvidence(box, reply) {
  if (reply.notice) box.append(el("p", reply.notice, "notice"));
  if (!reply.tools.length) return;
  const details = el("details");
  details.append(el("summary", `How I know this (${reply.tools.length} system check${reply.tools.length > 1 ? "s" : ""})`));
  for (const t of reply.tools) {
    details.append(el("p", `${t.tool} · ${t.ok ? t.source : t.note} · ${t.elapsed_ms} ms`));
    if (t.ok) details.append(el("pre", JSON.stringify(t.data, null, 2)));
  }
  box.append(details);
}

function setBusy(busy) {
  for (const button of document.querySelectorAll("button:not(#reset)")) button.disabled = busy;
  $("input").readOnly = busy;
}

async function ask(message) {
  if ($("input").readOnly || !message.trim()) return;
  const mine = generation;
  addMessage("user", message);
  $("input").value = "";
  setBusy(true);
  const pending = addMessage("bot", "Checking the hardware…");
  try {
    const response = await fetch("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ message, session_id: sessionId }),
    });
    const reply = await response.json();
    if (!response.ok) throw new Error(reply.error);
    if (mine !== generation) return;
    sessionId = reply.session_id;
    pending.firstChild.textContent = reply.text;
    addEvidence(pending, reply);
    pending.scrollIntoView({ block: "nearest" });
  } catch (error) {
    pending.firstChild.textContent = `That didn't work (${error.message}). Check the server is running and try again.`;
  } finally {
    setBusy(false);
    $("input").focus();
  }
}

$("form").addEventListener("submit", (event) => {
  event.preventDefault();
  ask($("input").value);
});
$("reset").addEventListener("click", () => {
  generation += 1;
  sessionId = "";
  $("log").replaceChildren($("log").firstElementChild);
});
$("chips").append(...SUGGESTIONS.map((text) => {
  const button = el("button", text);
  button.type = "button";
  button.addEventListener("click", () => ask(text));
  return button;
}));

loadSnapshot();
setInterval(() => { if (!document.hidden) loadSnapshot(); }, 15000);
