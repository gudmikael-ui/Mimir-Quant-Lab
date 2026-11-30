import type { OHLCBar } from "@/types";

const MAX_SCRIPT = 128_000;
const MAX_BARS = 60_000;
const MAX_RESULT = 8 * 1024 * 1024;
const TIMEOUT_MS = 30_000;
let activeRuns = 0;

const WORKER_SOURCE = String.raw`
const send = self.postMessage.bind(self);
const compile = Function;
const stringify = JSON.stringify;
self.onmessage = ({ data: { script, bars, argumentName, argument } }) => {
  self.onmessage = null;
  for (const capability of [
    'fetch', 'XMLHttpRequest', 'WebSocket', 'WebTransport', 'EventSource', 'importScripts',
    'Worker', 'SharedWorker', 'BroadcastChannel', 'indexedDB', 'caches', 'postMessage',
    'RTCPeerConnection', 'webkitRTCPeerConnection', 'setTimeout', 'setInterval',
  ]) {
    Object.defineProperty(self, capability, { value: undefined, configurable: false });
  }
  try {
    const result = argumentName === null
      ? compile('data', 'Math', '"use strict";\n' + script)(bars, Math)
      : compile('data', argumentName, 'Math', '"use strict";\n' + script)(bars, argument, Math);
    let nodes = 0;
    let chars = 0;
    const json = stringify(result, function (key, value) {
      chars += key.length + (typeof value === 'string' ? value.length : 0);
      if (++nodes > 500000 || chars > 2000000) throw new Error('Script result exceeds the output budget.');
      return value;
    });
    if (json === undefined || json.length > ${MAX_RESULT}) throw new Error('Script must return bounded JSON data.');
    send({ ok: true, json });
  } catch (error) {
    send({ ok: false, error: String(error && error.message || error).slice(0, 1000) });
  }
};`;

const BOOTSTRAP = `
window.addEventListener('message', function start(event) {
  if (event.source !== parent || !event.ports[0]) return;
  window.removeEventListener('message', start);
  const port = event.ports[0];
  const url = URL.createObjectURL(new Blob([${JSON.stringify(WORKER_SOURCE)}], { type: 'text/javascript' }));
  try {
    const worker = new Worker(url);
    worker.onmessage = ({ data }) => { worker.terminate(); port.postMessage(data); };
    worker.onerror = () => {
      worker.terminate();
      port.postMessage({ ok: false, error: 'The isolated worker could not run the script.' });
    };
    worker.postMessage(event.data);
  } catch {
    port.postMessage({ ok: false, error: 'This browser could not start the isolated script worker.' });
  } finally {
    URL.revokeObjectURL(url);
  }
});`;

export const SCRIPT_SANDBOX_HTML = `<!doctype html><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; connect-src 'none'; script-src 'unsafe-inline' 'unsafe-eval'; worker-src blob:; frame-src 'none'; form-action 'none'; base-uri 'none'">
<script>${BOOTSTRAP}</script>`;

/** Execute only in an opaque-origin frame and its CSP-bound worker. */
export async function runIsolatedScript(
  script: string, bars: OHLCBar[], argumentName: "params" | "config" | null = null, argument?: unknown,
): Promise<unknown> {
  assertJavaScript(script);
  if (script.length > MAX_SCRIPT || bars.length > MAX_BARS) {
    throw new Error("Script input exceeds the execution budget. Use fewer bars or a smaller script.");
  }
  if (activeRuns >= 2) throw new Error("Script execution is busy. Wait for another run to finish.");
  const frame = document.createElement("iframe");
  frame.sandbox.add("allow-scripts");
  frame.referrerPolicy = "no-referrer";
  frame.hidden = true;
  frame.title = "Isolated script runner";
  frame.srcdoc = SCRIPT_SANDBOX_HTML;
  const channel = new MessageChannel();
  activeRuns++;

  try {
    return await new Promise((resolve, reject) => {
      const timer = setTimeout(() => reject(new Error("Script execution timed out (30s).")), TIMEOUT_MS);
      channel.port1.onmessage = ({ data }) => {
        clearTimeout(timer);
        if (data?.ok === true && typeof data.json === "string" && data.json.length <= MAX_RESULT) {
          try {
            resolve(JSON.parse(data.json));
          } catch {
            reject(new Error("Script returned invalid JSON data."));
          }
        } else {
          reject(new Error(typeof data?.error === "string" ? data.error.slice(0, 1000) : "Invalid script result."));
        }
      };
      frame.addEventListener("load", () => {
        try {
          frame.contentWindow!.postMessage({ script, bars, argumentName, argument }, "*", [channel.port2]);
        } catch (error) {
          clearTimeout(timer);
          reject(error);
        }
      }, { once: true });
      document.body.append(frame);
    });
  } finally {
    channel.port1.close();
    channel.port2.close();
    frame.remove();
    activeRuns--;
  }
}


/** User guidance for legacy artifacts. The sandbox establishes ability to execute. */
export function assertJavaScript(script: string): void {
  if (/^\s*(?:```(?:python|py)\b|(?:async\s+)?def\s+\w+\s*\(|from\s+[\w.]+\s+import\s+)/m.test(script)) {
    throw new Error("Server-side Python is disabled. Convert the script to JavaScript and run it from the Code tab.");
  }
}
