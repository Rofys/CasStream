(function () {
  const STORAGE_KEY = "casstream_muted";
  let audioCtx = null;

  function isMuted() {
    try {
      return localStorage.getItem(STORAGE_KEY) === "1";
    } catch (e) {
      return false;
    }
  }

  function setMuted(muted) {
    try {
      localStorage.setItem(STORAGE_KEY, muted ? "1" : "0");
    } catch (e) {
      // ignore storage errors
    }
    syncToggleButtons();
  }

  function toggleMute() {
    const next = !isMuted();
    setMuted(next);
    if (!next) {
      playClick();
    }
    return next;
  }

  function getContext() {
    if (isMuted()) return null;
    const AudioContextClass = window.AudioContext || window.webkitAudioContext;
    if (!AudioContextClass) return null;
    if (!audioCtx) {
      audioCtx = new AudioContextClass();
    }
    if (audioCtx.state === "suspended") {
      audioCtx.resume().catch(function () {});
    }
    return audioCtx;
  }

  function playTone(freq, duration, type, volume, delay) {
    const ctx = getContext();
    if (!ctx) return;
    const now = ctx.currentTime + (delay || 0);
    const osc = ctx.createOscillator();
    const gain = ctx.createGain();
    osc.type = type || "sine";
    osc.frequency.setValueAtTime(freq, now);

    const vol = volume || 0.08;
    gain.gain.setValueAtTime(0.0001, now);
    gain.gain.exponentialRampToValueAtTime(vol, now + 0.01);
    gain.gain.exponentialRampToValueAtTime(0.0001, now + duration);

    osc.connect(gain);
    gain.connect(ctx.destination);
    osc.start(now);
    osc.stop(now + duration + 0.02);
  }

  function playNoiseBurst(duration, volume, filterFreq, delay) {
    const ctx = getContext();
    if (!ctx) return;
    const bufferSize = Math.max(1, Math.floor(ctx.sampleRate * duration));
    const buffer = ctx.createBuffer(1, bufferSize, ctx.sampleRate);
    const data = buffer.getChannelData(0);
    for (let i = 0; i < bufferSize; i++) {
      data[i] = (Math.random() * 2 - 1) * (1 - i / bufferSize);
    }

    const noise = ctx.createBufferSource();
    noise.buffer = buffer;

    const filter = ctx.createBiquadFilter();
    filter.type = "bandpass";
    filter.frequency.value = filterFreq || 1400;

    const gain = ctx.createGain();
    const now = ctx.currentTime + (delay || 0);
    gain.gain.setValueAtTime(volume || 0.06, now);
    gain.gain.exponentialRampToValueAtTime(0.0001, now + duration);

    noise.connect(filter);
    filter.connect(gain);
    gain.connect(ctx.destination);
    noise.start(now);
  }

  function playClick() {
    playTone(540, 0.045, "triangle", 0.05, 0);
  }

  function playSpinTick() {
    playTone(320 + Math.random() * 90, 0.03, "square", 0.025, 0);
  }

  function playReelStop(colIndex) {
    const freqs = [180, 210, 250];
    const f = freqs[colIndex % freqs.length] || 200;
    playTone(f, 0.09, "triangle", 0.09, 0);
    playTone(f * 1.5, 0.05, "sine", 0.05, 0.02);
  }

  function playWin(isBig) {
    const notes = isBig ? [523.25, 659.25, 783.99, 1046.5, 1318.5] : [523.25, 659.25, 783.99];
    notes.forEach(function (freq, idx) {
      playTone(freq, isBig ? 0.28 : 0.2, "triangle", 0.09, idx * 0.08);
    });
  }

  function playLose() {
    playTone(220, 0.14, "sine", 0.06, 0);
    playTone(175, 0.22, "sine", 0.05, 0.11);
  }

  function playCardDeal() {
    playNoiseBurst(0.07, 0.07, 1800, 0);
    playTone(280, 0.04, "sine", 0.03, 0.01);
  }

  function playCardFlip() {
    playNoiseBurst(0.05, 0.05, 2400, 0);
    playTone(460, 0.055, "triangle", 0.045, 0.01);
  }

  function playRouletteTick(speedRatio) {
    const pitch = 420 + (1 - Math.min(1, Math.max(0, speedRatio || 0))) * 240;
    playTone(pitch, 0.025, "triangle", 0.04, 0);
  }

  function playCaseReveal(rarity) {
    if (rarity === "legendary") {
      [523.25, 659.25, 783.99, 1046.5, 1318.5, 1567.98].forEach(function (f, i) {
        playTone(f, 0.35, "triangle", 0.1, i * 0.07);
      });
    } else if (rarity === "epic") {
      [440, 554.37, 659.25, 880].forEach(function (f, i) {
        playTone(f, 0.26, "triangle", 0.09, i * 0.075);
      });
    } else if (rarity === "rare") {
      [392, 493.88, 587.33].forEach(function (f, i) {
        playTone(f, 0.22, "sine", 0.08, i * 0.08);
      });
    } else {
      playTone(440, 0.14, "sine", 0.07, 0);
      playTone(554.37, 0.18, "sine", 0.07, 0.08);
    }
  }

  function syncToggleButtons() {
    const muted = isMuted();
    document.querySelectorAll("[data-sound-toggle]").forEach(function (btn) {
      btn.setAttribute("aria-pressed", muted ? "true" : "false");
      btn.classList.toggle("is-muted", muted);
      const labelEl = btn.querySelector("[data-sound-label]");
      const iconOn = btn.querySelector("[data-sound-icon-on]");
      const iconOff = btn.querySelector("[data-sound-icon-off]");
      if (labelEl) labelEl.textContent = muted ? "Звук выкл" : "Звук вкл";
      if (iconOn) iconOn.style.display = muted ? "none" : "inline-flex";
      if (iconOff) iconOff.style.display = muted ? "inline-flex" : "none";
    });
  }

  document.addEventListener("DOMContentLoaded", function () {
    syncToggleButtons();
    document.querySelectorAll("[data-sound-toggle]").forEach(function (btn) {
      btn.addEventListener("click", function () {
        toggleMute();
      });
    });
  });

  window.CasSound = {
    isMuted: isMuted,
    setMuted: setMuted,
    toggleMute: toggleMute,
    playClick: playClick,
    playSpinTick: playSpinTick,
    playReelStop: playReelStop,
    playWin: playWin,
    playLose: playLose,
    playCardDeal: playCardDeal,
    playCardFlip: playCardFlip,
    playRouletteTick: playRouletteTick,
    playCaseReveal: playCaseReveal,
  };
})();
