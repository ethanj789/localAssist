// AudioWorklet: downsample the mic to 16 kHz mono and post Int16 LE frames.
// Loaded via audioContext.audioWorklet.addModule(); runs on the audio thread.
// Options: processorOptions = { inputSampleRate, targetSampleRate, frameSamples }.

class PcmDownsampler extends AudioWorkletProcessor {
  constructor(options) {
    super();
    const o = (options && options.processorOptions) || {};
    this.inRate = o.inputSampleRate || sampleRate; // sampleRate is a worklet global
    this.outRate = o.targetSampleRate || 16000;
    this.frameSamples = o.frameSamples || 800; // 50ms @ 16kHz
    this.ratio = this.inRate / this.outRate;
    this._pos = 0; // fractional read position into the running input
    this._acc = []; // accumulated output samples (Float32) awaiting a full frame
  }

  process(inputs) {
    const ch = inputs[0] && inputs[0][0];
    if (!ch || ch.length === 0) return true;

    // Linear-interpolation resample from inRate to outRate.
    for (let i = this._pos; i < ch.length; i += this.ratio) {
      const idx = Math.floor(i);
      const frac = i - idx;
      const a = ch[idx];
      const b = idx + 1 < ch.length ? ch[idx + 1] : a;
      this._acc.push(a + (b - a) * frac);
    }
    // Carry the fractional remainder so frame boundaries don't drift across blocks.
    this._pos -= ch.length;
    while (this._pos < 0) this._pos += this.ratio;

    while (this._acc.length >= this.frameSamples) {
      const chunk = this._acc.splice(0, this.frameSamples);
      const pcm = new Int16Array(chunk.length);
      for (let j = 0; j < chunk.length; j++) {
        let s = Math.max(-1, Math.min(1, chunk[j]));
        pcm[j] = s < 0 ? s * 0x8000 : s * 0x7fff;
      }
      this.port.postMessage(pcm.buffer, [pcm.buffer]);
    }
    return true;
  }
}

registerProcessor('pcm-downsampler', PcmDownsampler);
