// Portable mic -> 16 kHz mono Int16 PCM capture. No app-DOM assumptions, so it
// can be reused as-is by a future extension dictation client.

export const TARGET_SAMPLE_RATE = 16000;
export const FRAME_SAMPLES = 800; // 50ms @ 16kHz; tune here.

// URL of the worklet processor, relative to this module.
const WORKLET_URL = new URL('./pcmWorklet.js', import.meta.url);

export class PcmCapture {
  constructor() {
    this.stream = null;
    this.ctx = null;
    this.node = null;
    this.source = null;
  }

  // start(onFrame): onFrame receives an ArrayBuffer of Int16 LE samples per
  // frame. Rejects if the mic is denied or the worklet can't load.
  async start(onFrame) {
    this.stream = await navigator.mediaDevices.getUserMedia({
      audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true },
    });
    this.ctx = new (window.AudioContext || window.webkitAudioContext)();
    await this.ctx.audioWorklet.addModule(WORKLET_URL);

    this.source = this.ctx.createMediaStreamSource(this.stream);
    this.node = new AudioWorkletNode(this.ctx, 'pcm-downsampler', {
      numberOfInputs: 1,
      numberOfOutputs: 0,
      processorOptions: {
        inputSampleRate: this.ctx.sampleRate,
        targetSampleRate: TARGET_SAMPLE_RATE,
        frameSamples: FRAME_SAMPLES,
      },
    });
    this.node.port.onmessage = (e) => onFrame(e.data);
    this.source.connect(this.node);
  }

  async stop() {
    try { this.source && this.source.disconnect(); } catch { /* ignore */ }
    try { this.node && this.node.port && (this.node.port.onmessage = null); } catch { /* ignore */ }
    try { this.node && this.node.disconnect(); } catch { /* ignore */ }
    try { this.stream && this.stream.getTracks().forEach((t) => t.stop()); } catch { /* ignore */ }
    try { this.ctx && (await this.ctx.close()); } catch { /* ignore */ }
    this.source = this.node = this.stream = this.ctx = null;
  }
}
