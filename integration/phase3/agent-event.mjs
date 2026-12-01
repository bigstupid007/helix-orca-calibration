// Uses only Moonraker's identify and Agent event methods. It cannot start a job.
import { isIPv4 } from "node:net";

const [host] = process.argv.slice(2);
const event = "helix_orca_phase3.state.v1";
const maxBytes = 4096;
if (!isIPv4(host)) throw new Error("Expected the qualified LAN address.");
let input = "";
for await (const part of process.stdin) {
  input += part.toString("ascii");
  if (input.length > maxBytes) throw new Error("Phase 3 event is too large.");
}
const data = JSON.parse(input);
if (data.schema !== "helix-orca-temperature/v3" ||
    !["offer", "ready", "printing", "complete", "applied", "refused", "failed", "uncertain"].includes(data.phase)) {
  throw new Error("Unsupported Phase 3 event.");
}

const ws = new WebSocket(`ws://${host}:7125/websocket`);
const timeout = setTimeout(() => {
  ws.close();
  console.error("Moonraker Agent event timed out.");
  process.exit(1);
}, 6000);
function send(id, method, params) {
  ws.send(JSON.stringify({ jsonrpc: "2.0", id, method, params }));
}
let waitingFor = 1;
ws.addEventListener("open", () => send(1, "server.connection.identify", {
  client_name: "helix-orca-phase3",
  version: "0.1.0",
  type: "agent",
  url: "https://github.com/bigstupid007/helix-orca-calibration/issues/18",
}), { once: true });
ws.addEventListener("message", ({ data: body }) => {
  if (typeof body !== "string" || body.length > 65536) return;
  const response = JSON.parse(body);
  if (response.id !== waitingFor) return;
  if (response.error || !response.result) throw new Error("Moonraker rejected the Phase 3 event.");
  if (response.id === 1) {
    waitingFor = 2;
    send(2, "connection.send_event", { event, data });
  } else {
    waitingFor = null;
    clearTimeout(timeout);
    ws.close();
  }
});
ws.addEventListener("error", () => {
  clearTimeout(timeout);
  console.error("Could not deliver the Phase 3 event.");
  process.exit(1);
}, { once: true });
ws.addEventListener("close", () => {
  clearTimeout(timeout);
  if (waitingFor !== null) process.exitCode = 1;
}, { once: true });
