"use strict";

/** 墨圈的两段声：落笔（短促噪声）与落印（闷响）。WebAudio 现场合成，没有音频文件。
 *
 *  与 `sfx-skill-ink.js` 同姿态：没有 AudioContext 时静默降级（不抛错）。
 */
window.SgsEnsoSfx = (function () {
  let ctx = null;

  function audio() {
    if (ctx) return ctx;
    const Ctor = typeof window !== "undefined" && (window.AudioContext || window.webkitAudioContext);
    if (!Ctor) return null;
    try {
      ctx = new Ctor();
    } catch (error) {
      ctx = null;
    }
    return ctx;
  }

  function noise(at, duration, gain, freq) {
    const ac = audio();
    if (!ac) return null;
    const frames = Math.max(1, Math.floor(ac.sampleRate * duration));
    const buffer = ac.createBuffer(1, frames, ac.sampleRate);
    const data = buffer.getChannelData(0);
    for (let i = 0; i < frames; i += 1) data[i] = (Math.random() * 2 - 1) * (1 - i / frames);
    const source = ac.createBufferSource();
    source.buffer = buffer;
    const filter = ac.createBiquadFilter();
    filter.type = "bandpass";
    filter.frequency.value = freq;
    const amp = ac.createGain();
    amp.gain.value = gain;
    source.connect(filter);
    filter.connect(amp);
    amp.connect(ac.destination);
    source.start(at);
    return source;
  }

  function brush() {
    const ac = audio();
    if (!ac) return null;
    return noise(ac.currentTime, 0.18, 0.05, 1400);
  }

  function seal() {
    const ac = audio();
    if (!ac) return null;
    const at = ac.currentTime;
    noise(at, 0.22, 0.08, 320);
    const osc = ac.createOscillator();
    const amp = ac.createGain();
    osc.type = "sine";
    osc.frequency.setValueAtTime(180, at);
    osc.frequency.exponentialRampToValueAtTime(90, at + 0.16);
    amp.gain.setValueAtTime(0.09, at);
    amp.gain.exponentialRampToValueAtTime(0.0001, at + 0.22);
    osc.connect(amp);
    amp.connect(ac.destination);
    osc.start(at);
    osc.stop(at + 0.24);
    return osc;
  }

  return { brush, seal };
})();
