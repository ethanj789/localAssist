// WebSocket client for the backend STT service (/stt/stream). Streams mic PCM
// up and surfaces partial/final text back. Transport-only; UI wiring lives in
// the mic-button binding below.

import { PcmCapture } from '../utils/pcmCapture.js';
import { showToast } from '../utils/dom.js';
import { sendMessage, isStreaming } from './chat.js';

function sttUrl() {
  const proto = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
  return `${proto}//${window.location.host}/stt/stream`;
}

export class SttSession {
  // handlers: { onPartial(text), onFinal(text), onError(msg), onReady() }
  constructor(handlers = {}) {
    this.h = handlers;
    this.ws = null;
    this.capture = null;
    this.active = false;
  }

  async start(source = 'chat') {
    if (this.active) return;
    this.active = true;

    this.ws = new WebSocket(sttUrl());
    this.ws.binaryType = 'arraybuffer';

    this.ws.onmessage = (e) => {
      let msg;
      try { msg = JSON.parse(e.data); } catch { return; }
      if (msg.type === 'partial') this.h.onPartial && this.h.onPartial(msg.text || '');
      else if (msg.type === 'final') this.h.onFinal && this.h.onFinal(msg.text || '');
      else if (msg.type === 'ready') this.h.onReady && this.h.onReady();
      else if (msg.type === 'error') {
        this.h.onError && this.h.onError(msg.message || 'stt error');
        this.stop();
      }
    };
    this.ws.onerror = () => { this.h.onError && this.h.onError('connection error'); this.stop(); };
    this.ws.onclose = () => { this.active = false; };

    await new Promise((resolve, reject) => {
      this.ws.onopen = resolve;
      const t = setTimeout(() => reject(new Error('stt connect timeout')), 5000);
      this.ws.addEventListener('open', () => clearTimeout(t), { once: true });
    });

    this.ws.send(JSON.stringify({ type: 'start', source, sampleRate: 16000 }));

    this.capture = new PcmCapture();
    try {
      await this.capture.start((frame) => {
        if (this.ws && this.ws.readyState === WebSocket.OPEN) this.ws.send(frame);
      });
    } catch (err) {
      this.h.onError && this.h.onError(
        err && err.name === 'NotAllowedError' ? 'microphone access denied' : 'microphone unavailable'
      );
      this.stop();
    }
  }

  async stop() {
    this.active = false;
    if (this.capture) { await this.capture.stop(); this.capture = null; }
    if (this.ws) {
      try {
        if (this.ws.readyState === WebSocket.OPEN) this.ws.send(JSON.stringify({ type: 'stop' }));
      } catch { /* ignore */ }
      try { this.ws.close(); } catch { /* ignore */ }
      this.ws = null;
    }
  }
}

// ── Mic button wiring (chat composer) ────────────────────────────────────────

let session = null;
let listening = false;
let baseText = ''; // composer text captured when dictation starts
let silenceTimer = null;

// After this long with no new final from the recognizer, auto-send what's in
// the composer. Azure emits a final per pause, so we debounce instead of
// sending on every final (which would fire a message each time you breathe).
const AUTO_SEND_SILENCE_MS = 1500;

function setButton(rec) {
  const btn = document.getElementById('web-speech-btn');
  if (!btn) return;
  btn.classList.toggle('recording', rec);
  btn.textContent = rec ? '●' : '🎙';
}

export function bindSttButton() {
  const btn = document.getElementById('web-speech-btn');
  if (!btn) return;
  btn.addEventListener('click', (e) => {
    e.preventDefault();
    if (listening) stopDictation();
    else startDictation();
  });
}

async function startDictation() {
  const input = document.getElementById('user-input');
  if (!input) return;
  baseText = input.value ? input.value.replace(/\s*$/, '') + ' ' : '';
  listening = true;
  setButton(true);
  input.placeholder = 'Listening...';

  session = new SttSession({
    onPartial: (text) => {
      input.value = baseText + text;
      armAutoSend(); // partials mean you're still talking — keep the timer alive
    },
    onFinal: (text) => {
      baseText = (baseText + text).replace(/\s*$/, '') + ' ';
      input.value = baseText;
      armAutoSend();
    },
    onError: (msg) => { showToast(msg); stopDictation(); },
  });

  try {
    await session.start('chat');
  } catch {
    showToast('could not start voice input');
    stopDictation();
  }
}

function armAutoSend() {
  clearTimeout(silenceTimer);
  silenceTimer = setTimeout(async () => {
    const input = document.getElementById('user-input');
    const text = input ? input.value.trim() : '';
    if (!text || isStreaming) return;
    await stopDictation();
    if (input) { input.value = ''; input.style.height = 'auto'; }
    sendMessage(text);
  }, AUTO_SEND_SILENCE_MS);
}

async function stopDictation() {
  listening = false;
  clearTimeout(silenceTimer);
  setButton(false);
  const input = document.getElementById('user-input');
  if (input) {
    input.placeholder = 'Ask anything...';
    input.value = input.value.replace(/\s*$/, '');
  }
  if (session) { await session.stop(); session = null; }
}
