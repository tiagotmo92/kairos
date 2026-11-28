/* K.A.I.R.O.S. HUD Frontend — Voz, Chat, Biblioteca ai-memory, Rotinas e WebSocket */

const state = {
  voiceEnabled: true,
  wakeWordMode: false,
  wakeArmedUntil: 0,
  isSpeaking: false,
  isRecording: false,
  isTestingMic: false,
  recognition: null,
  ws: null,
  useMediaRecorderFallback: true,
  selectedMicId: localStorage.getItem("kairos_mic_id") || "",
  mediaRecorder: null,
  recordedChunks: [],
  micStream: null,
  audioCtx: null,
  meterRaf: null,
  lastPeakLevel: 0,
};

function stripEmojis(text) {
  return String(text || "")
    .replace(/[\p{Extended_Pictographic}\uFE0F\u200D]/gu, " ")
    .replace(/[*_`#]+/g, " ")
    .replace(/\s+/g, " ")
    .trim();
}

function playWakeChime() {
  try {
    const AudioCtx = window.AudioContext || window.webkitAudioContext;
    if (!AudioCtx) return;
    const ctx = new AudioCtx();
    const now = ctx.currentTime;
    // Bipe futurista de dois tons (estilo Alexa/Jarvis)
    [587.33, 880].forEach((freq, i) => {
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      osc.type = "sine";
      osc.frequency.setValueAtTime(freq, now + i * 0.09);
      gain.gain.setValueAtTime(0.001, now + i * 0.09);
      gain.gain.exponentialRampToValueAtTime(0.14, now + i * 0.09 + 0.02);
      gain.gain.exponentialRampToValueAtTime(0.001, now + i * 0.09 + 0.16);
      osc.connect(gain);
      gain.connect(ctx.destination);
      osc.start(now + i * 0.09);
      osc.stop(now + i * 0.09 + 0.17);
    });
    setTimeout(() => ctx.close().catch(() => {}), 450);
  } catch (_) {}
}

function pauseWakeDuringSpeech() {
  state.isSpeaking = true;
  if (state.wakeWordMode && state.recognition && state.isRecording) {
    try { state.recognition.stop(); } catch (_) {}
  }
}

function resumeWakeAfterSpeech() {
  state.isSpeaking = false;
  if (state.wakeWordMode && state.recognition) {
    setTimeout(() => {
      if (state.wakeWordMode && !state.isSpeaking && !state.isRecording) {
        try { state.recognition.start(); } catch (_) {}
      }
    }, 350);
  }
}

const $ = (sel) => document.querySelector(sel);
const $$ = (sel) => Array.from(document.querySelectorAll(sel));

function showToast(text, kind = "info") {
  const container = $("#toast-container");
  const el = document.createElement("div");
  el.className = `toast ${kind}`;
  el.textContent = text;
  container.appendChild(el);
  setTimeout(() => el.remove(), 5200);
}

function setOrbState(mode, label, hint) {
  const core = $("#orb-core");
  core.classList.remove("listening", "thinking", "speaking");
  if (mode) core.classList.add(mode);
  $("#orb-state").textContent = label;
  if (hint) $("#orb-hint").textContent = hint;
}

async function api(path, options = {}) {
  const resp = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    credentials: "same-origin",
    ...options,
  });
  if (resp.status === 401 && !path.startsWith("/api/auth/")) {
    showLoginOverlay("Sessão expirada — faça login novamente.");
    throw new Error("Autenticação necessária.");
  }
  if (!resp.ok) {
    const err = await resp.text();
    throw new Error(err || `HTTP ${resp.status}`);
  }
  return resp.json();
}

function showLoginOverlay(errorMsg = "") {
  $("#login-overlay").classList.remove("hidden");
  $("#login-error").textContent = errorMsg;
  setTimeout(() => $("#login-password")?.focus(), 80);
}

function hideLoginOverlay() {
  $("#login-overlay").classList.add("hidden");
  $("#login-error").textContent = "";
}

async function syncWithSupabase() {
  const btn = $("#btn-sync");
  if (btn) btn.textContent = "🔄 Sincronizando...";
  try {
    const res = await api("/api/sync", { method: "POST" });
    if (res.ok && res.synced) {
      const c = res.counts || {};
      showToast(`Sincronizado com Supabase! (${c.memories || 0} memórias, ${c.reminders || 0} lembretes, ${c.conversations || 0} msgs)`);
      await Promise.all([refreshMemories(), refreshReminders(), refreshRoutines(), refreshActivity()]);
      $("#chat-messages").innerHTML = "";
      await loadConversationHistory();
    } else {
      showToast(res.reason || res.error || "Configure SUPABASE_SERVICE_ROLE_KEY no .env para ativar o sync na nuvem.", "warn");
    }
  } catch (err) {
    showToast(`Erro no sync: ${err.message}`, "warn");
  } finally {
    if (btn) btn.textContent = "🔄 Sync";
  }
}

// ------------------------------------------------------------------
// Chat & Speech Output
// ------------------------------------------------------------------
function appendMessage(role, content, tools = [], memories = []) {
  const container = $("#chat-messages");
  const div = document.createElement("div");
  div.className = `msg ${role}`;
  div.textContent = content;

  if ((tools && tools.length) || (memories && memories.length)) {
    const meta = document.createElement("div");
    meta.className = "msg-meta";
    (tools || []).forEach((t) => {
      const tag = document.createElement("span");
      tag.className = "tool-tag";
      tag.textContent = `⚙ ${typeof t === "string" ? t : t.name}`;
      meta.appendChild(tag);
    });
    (memories || []).forEach((m) => {
      const tag = document.createElement("span");
      tag.className = "tool-tag";
      tag.textContent = `🧠 ${m.title}`;
      meta.appendChild(tag);
    });
    div.appendChild(meta);
  }

  container.appendChild(div);
  container.scrollTop = container.scrollHeight;
}

function speakFallbackBrowser(text) {
  if (!state.voiceEnabled || !("speechSynthesis" in window)) return;
  window.speechSynthesis.cancel();
  const cleanText = stripEmojis(text);
  if (!cleanText) return;
  const utter = new SpeechSynthesisUtterance(cleanText);
  utter.lang = "pt-BR";
  utter.rate = 1.04;
  utter.onstart = () => {
    pauseWakeDuringSpeech();
    setOrbState("speaking", "FALANDO", "Respondendo por voz...");
  };
  utter.onend = () => {
    setOrbState("", "PRONTO", state.wakeWordMode ? 'Aguardando "Kairós"...' : "Clique no núcleo ou use o microfone para falar");
    resumeWakeAfterSpeech();
  };
  window.speechSynthesis.speak(utter);
}

function playReplyAudio(audioUrl, fallbackText) {
  if (!state.voiceEnabled) return;
  if (audioUrl) {
    const audio = $("#kairos-audio");
    audio.src = audioUrl;
    audio.onplay = () => {
      pauseWakeDuringSpeech();
      setOrbState("speaking", "FALANDO", "Voz neural pt-BR ativa...");
    };
    audio.onended = () => {
      setOrbState("", "PRONTO", state.wakeWordMode ? 'Aguardando "Kairós"...' : "Clique no núcleo ou use o microfone para falar");
      resumeWakeAfterSpeech();
    };
    audio.onerror = () => speakFallbackBrowser(fallbackText);
    audio.play().catch(() => speakFallbackBrowser(fallbackText));
  } else {
    speakFallbackBrowser(fallbackText);
  }
}

async function sendMessage(text) {
  const clean = text.trim();
  if (!clean) return;

  appendMessage("user", clean);
  $("#chat-input").value = "";
  setOrbState("thinking", "PENSANDO", "Consultando memória e ferramentas...");

  try {
    const data = await api("/api/chat", {
      method: "POST",
      body: JSON.stringify({ message: clean, speak: state.voiceEnabled }),
    });
    appendMessage("assistant", data.reply, data.tools_used, data.memories_referenced);
    $("#chat-meta").textContent = `Provedor: ${data.provider}`;
    setOrbState("", "PRONTO", "Clique no núcleo ou use o microfone para falar");
    playReplyAudio(data.audio_url, data.reply);

    // Refresh side panels in case tools created memories/reminders/confirmations
    refreshMemories();
    refreshReminders();
    refreshSafety();
    refreshActivity();
  } catch (err) {
    setOrbState("", "ERRO", "Falha de comunicação com o servidor");
    appendMessage("system", `Ops, erro ao conversar com o K.A.I.R.O.S.: ${err.message}`);
  }
}

// ------------------------------------------------------------------
// Microphone Picker & Live Volume Meter (Web Audio API)
// ------------------------------------------------------------------
async function populateMicList() {
  if (!navigator.mediaDevices || !navigator.mediaDevices.enumerateDevices) return;
  try {
    const devices = await navigator.mediaDevices.enumerateDevices();
    const mics = devices.filter((d) => d.kind === "audioinput");
    const sel = $("#mic-select");
    if (!sel) return;
    const current = state.selectedMicId;
    sel.innerHTML = '<option value="">Microfone padrão do sistema</option>';
    mics.forEach((m, idx) => {
      const opt = document.createElement("option");
      opt.value = m.deviceId;
      opt.textContent = m.label || `Microfone ${idx + 1}`;
      if (m.deviceId === current) opt.selected = true;
      sel.appendChild(opt);
    });
  } catch (_) {}
}

async function startMicMeter(onLevel = null) {
  if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
    throw new Error("Navegador sem acesso a microfone (navigator.mediaDevices indisponível).");
  }
  stopMicMeter();
  const audioConstraint = state.selectedMicId
    ? { deviceId: { exact: state.selectedMicId }, echoCancellation: true, noiseSuppression: true }
    : { echoCancellation: true, noiseSuppression: true };

  let stream;
  try {
    stream = await navigator.mediaDevices.getUserMedia({ audio: audioConstraint });
  } catch (_) {
    // Fallback to system default if saved deviceId disappeared
    state.selectedMicId = "";
    stream = await navigator.mediaDevices.getUserMedia({ audio: true });
  }
  state.micStream = stream;
  state.lastPeakLevel = 0;
  populateMicList();

  const AudioCtx = window.AudioContext || window.webkitAudioContext;
  if (AudioCtx) {
    const ctx = new AudioCtx();
    if (ctx.state === "suspended") {
      await ctx.resume().catch(() => {});
    }
    state.audioCtx = ctx;
    const src = ctx.createMediaStreamSource(stream);
    const analyser = ctx.createAnalyser();
    analyser.fftSize = 256;
    src.connect(analyser);
    const data = new Uint8Array(analyser.frequencyBinCount);
    $("#mic-meter").classList.add("active");

    const tick = () => {
      if (!state.micStream) return;
      analyser.getByteTimeDomainData(data);
      let sum = 0;
      for (let i = 0; i < data.length; i++) {
        const v = (data[i] - 128) / 128;
        sum += v * v;
      }
      const rms = Math.sqrt(sum / data.length);
      const pct = Math.min(100, Math.round(rms * 480));
      if (pct > state.lastPeakLevel) state.lastPeakLevel = pct;
      $("#mic-meter-fill").style.width = `${pct}%`;
      if (onLevel) onLevel(pct);
      state.meterRaf = requestAnimationFrame(tick);
    };
    tick();
  }
  return stream;
}

function stopMicMeter() {
  state.isTestingMic = false;
  const testBtn = $("#btn-test-mic");
  if (testBtn) testBtn.textContent = "Testar";
  if (state.meterRaf) {
    cancelAnimationFrame(state.meterRaf);
    state.meterRaf = null;
  }
  if (state.audioCtx) {
    state.audioCtx.close().catch(() => {});
    state.audioCtx = null;
  }
  if (state.micStream) {
    state.micStream.getTracks().forEach((t) => t.stop());
    state.micStream = null;
  }
  $("#mic-meter").classList.remove("active");
  $("#mic-meter-fill").style.width = "0%";
}

async function toggleTestMic() {
  if (state.isTestingMic) {
    stopMicMeter();
    $("#orb-live").textContent = "";
    return;
  }
  try {
    state.isTestingMic = true;
    $("#btn-test-mic").textContent = "Parar";
    $("#orb-live").textContent = "Fale 'Alô' e veja se a barra acima mexe...";
    await startMicMeter((pct) => {
      if (pct >= 8) {
        $("#orb-live").textContent = `Microfone captando bem! (nível ${pct}%)`;
      }
    });
  } catch (err) {
    state.isTestingMic = false;
    $("#btn-test-mic").textContent = "Testar";
    showToast(`Erro ao abrir microfone: ${err.message}`, "warn");
  }
}

// ------------------------------------------------------------------
// Browser Speech Recognition + Direct Audio Recorder Fallback
// ------------------------------------------------------------------
function initSpeechRecognition() {
  const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!SR) {
    state.useMediaRecorderFallback = true;
    return null;
  }
  const rec = new SR();
  rec.lang = "pt-BR";
  rec.interimResults = true;
  rec.maxAlternatives = 1;

  rec.onstart = () => {
    state.isRecording = true;
    $("#btn-mic").classList.add("recording");
    $("#orb-live").textContent = "";
    setOrbState(
      "listening",
      "OUVINDO",
      state.wakeWordMode ? "Escuta contínua ativa — diga 'Kairós...'" : "Pode falar agora em português..."
    );
  };

  rec.onresult = (event) => {
    let interim = "";
    let finalText = "";
    for (let i = event.resultIndex; i < event.results.length; i++) {
      const chunk = event.results[i][0].transcript;
      if (event.results[i].isFinal) {
        finalText += chunk;
      } else {
        interim += chunk;
      }
    }
    const preview = (finalText || interim).trim();
    if (preview) {
      $("#orb-live").textContent = `"${preview}"`;
    }
    if (!finalText.trim()) return;

    const transcript = finalText.trim();
    if (state.wakeWordMode) {
      if (state.isSpeaking) return;
      const lower = transcript.toLowerCase();

      // Se acabou de chamar "Kairós" sozinho nos últimos 8s, aceita o comando direto (estilo Alexa!)
      if (Date.now() < state.wakeArmedUntil) {
        state.wakeArmedUntil = 0;
        playWakeChime();
        sendMessage(transcript);
        return;
      }

      // Cobre variações fonéticas comuns em pt-BR (Kairós, Cairos, Queiroz, Cairo, Kairo)
      const match = lower.match(/\b(?:(?:ei|oi|ol[aá]|ok)\s+)?(kair[oó]s|cair[oó]s|cairo|kairo|queir[oó]z|queir[oó]s|kairoz|kiros)\b[,:\s]*(.*)/i);
      if (match) {
        const command = (match[2] || "").trim();
        playWakeChime();
        if (command) {
          showToast(`Kairós ativado: "${command}"`);
          sendMessage(command);
        } else {
          // Chamou só "Kairós!" -> abre janela de 8 segundos para ouvir o comando
          state.wakeArmedUntil = Date.now() + 8000;
          setOrbState("listening", "PODE FALAR", "Kairós ativado — diga seu comando agora!");
          $("#orb-live").textContent = "Ouvindo seu comando...";
          showToast("Kairós ativado! Pode falar seu comando.");
        }
      } else {
        $("#orb-hint").textContent = `Em espera — diga "Kairós..." (ouvi: "${transcript.slice(0, 32)}")`;
      }
      return;
    }

    sendMessage(transcript);
  };

  rec.onerror = (event) => {
    const code = event.error || "unknown";
    state.isRecording = false;
    $("#btn-mic").classList.remove("recording");
    stopMicMeter();

    if (code === "not-allowed" || code === "service-not-allowed") {
      showToast("Microfone bloqueado! Clique no ícone de cadeado ao lado da URL e permita o microfone.", "warn");
      setOrbState("", "BLOQUEADO", "Permita o microfone no navegador e tente novamente");
      state.wakeWordMode = false;
      updateWakeWordBtn();
    } else if (code === "audio-capture") {
      showToast("Nenhum microfone ativo encontrado. Verifique o microfone padrão no Windows.", "warn");
      setOrbState("", "SEM MIC", "Confira seu microfone nas configurações de som do Windows");
    } else if (code === "network") {
      state.useMediaRecorderFallback = true;
      updateSttModeBtn();
      showToast(
        "Reconhecimento nativo do navegador falhou (erro de rede — comum no Brave/Opera/Edge). Troquei automaticamente para 'Mic: Áudio IA'!",
        "warn"
      );
      setOrbState("", "ÁUDIO IA", "Clique no núcleo para gravar e clique de novo para enviar");
      state.wakeWordMode = false;
      updateWakeWordBtn();
    } else if (code === "no-speech") {
      if (!state.wakeWordMode) {
        showToast("Não captei nenhuma fala — teste falar mais perto do microfone.", "warn");
        setOrbState("", "PRONTO", "Não captei fala; clique no núcleo para tentar de novo");
      }
    } else if (code !== "aborted") {
      showToast(`Erro no microfone (${code}).`, "warn");
      setOrbState("", "PRONTO", `Erro de voz: ${code}`);
    }
  };

  rec.onend = () => {
    state.isRecording = false;
    $("#btn-mic").classList.remove("recording");
    if (state.wakeWordMode && !state.isSpeaking) {
      setTimeout(() => {
        if (state.wakeWordMode && !state.isSpeaking) {
          try { rec.start(); } catch (_) {}
        }
      }, 350);
    } else if (!state.wakeWordMode) {
      stopMicMeter();
      if (!$("#orb-core").classList.contains("thinking") && !$("#orb-core").classList.contains("speaking")) {
        setOrbState("", "PRONTO", "Clique no núcleo ou use o microfone para falar");
      }
    }
  };

  return rec;
}

function updateSttModeBtn() {
  const btn = $("#btn-stt-mode");
  if (!btn) return;
  btn.classList.toggle("active", state.useMediaRecorderFallback);
  btn.textContent = state.useMediaRecorderFallback ? "🎧 Mic: Áudio IA" : "🎧 Mic: Navegador";
}

function updateWakeWordBtn() {
  const btn = $("#btn-wakeword");
  btn.classList.toggle("active", state.wakeWordMode);
  btn.textContent = state.wakeWordMode ? '🎙️ Modo "Kairós": ON' : '🎙️ Modo "Kairós": OFF';
}

async function toggleDirectAudioRecording() {
  if (state.mediaRecorder && state.mediaRecorder.state === "recording") {
    state.mediaRecorder.stop();
    return;
  }

  let heardVoice = false;
  let lastVoiceTs = Date.now();
  const startedAt = Date.now();
  let silenceTimer = null;

  try {
    const stream = await startMicMeter((pct) => {
      if (pct >= 8) {
        heardVoice = true;
        lastVoiceTs = Date.now();
        $("#orb-live").textContent = "Captando sua voz... (envia ao pausar)";
      }
    });

    state.recordedChunks = [];
    const mime = MediaRecorder.isTypeSupported("audio/webm;codecs=opus")
      ? "audio/webm;codecs=opus"
      : "audio/webm";
    const mr = new MediaRecorder(stream, { mimeType: mime });
    state.mediaRecorder = mr;

    mr.ondataavailable = (e) => {
      if (e.data && e.data.size > 0) state.recordedChunks.push(e.data);
    };

    mr.onstart = () => {
      state.isRecording = true;
      $("#btn-mic").classList.add("recording");
      $("#orb-live").textContent = "Pode falar! (ou clique no núcleo para enviar)";
      setOrbState("listening", "OUVINDO", "Fale agora — envia automaticamente ao terminar");

      silenceTimer = setInterval(() => {
        if (!state.mediaRecorder || state.mediaRecorder.state !== "recording") {
          clearInterval(silenceTimer);
          return;
        }
        const now = Date.now();
        // Auto-stop 1.2s after user finishes speaking
        if (heardVoice && now - lastVoiceTs > 1200) {
          clearInterval(silenceTimer);
          state.mediaRecorder.stop();
        } else if (!heardVoice && now - startedAt > 4500 && state.lastPeakLevel < 4) {
          $("#orb-live").textContent = "⚠ Microfone em 0% — troque o microfone na lista abaixo!";
        }
      }, 250);
    };

    mr.onstop = async () => {
      if (silenceTimer) clearInterval(silenceTimer);
      state.isRecording = false;
      $("#btn-mic").classList.remove("recording");
      const peak = state.lastPeakLevel;
      stopMicMeter();

      if (peak < 3) {
        showToast(
          "O microfone selecionado não captou nenhum som (0%). Escolha outro microfone na lista abaixo do orbe e clique em Testar!",
          "warn"
        );
        setOrbState("", "SEM ÁUDIO", "Troque o microfone na lista abaixo do orbe");
        return;
      }

      const blob = new Blob(state.recordedChunks, { type: mime });
      if (blob.size < 500) {
        setOrbState("", "PRONTO", "Áudio muito curto — tente gravar novamente");
        return;
      }
      setOrbState("thinking", "TRANSCREVENDO", "Transcrevendo sua fala com Gemini...");
      const ctrl = new AbortController();
      const abortId = setTimeout(() => ctrl.abort(), 22000);
      try {
        const resp = await fetch("/api/voice/transcribe", {
          method: "POST",
          headers: { "Content-Type": mime },
          body: blob,
          signal: ctrl.signal,
        });
        clearTimeout(abortId);
        const data = await resp.json();
        if (data.ok && data.transcript) {
          $("#orb-live").textContent = `"${data.transcript}"`;
          await sendMessage(data.transcript);
        } else {
          showToast(data.error || "Não foi possível transcrever o áudio.", "warn");
          appendMessage("system", data.error || "Não foi possível transcrever o áudio.");
          setOrbState("", "PRONTO", "Clique no núcleo ou use o microfone para falar");
        }
      } catch (err) {
        clearTimeout(abortId);
        const msg = err.name === "AbortError" ? "Tempo esgotado ao transcrever — tente novamente." : err.message;
        showToast(`Erro ao enviar áudio: ${msg}`, "warn");
        setOrbState("", "PRONTO", "Clique no núcleo para tentar de novo");
      }
    };

    mr.start();
  } catch (err) {
    if (silenceTimer) clearInterval(silenceTimer);
    showToast(`Erro ao abrir microfone: ${err.message}`, "warn");
    setOrbState("", "BLOQUEADO", "Verifique a permissão de microfone do navegador");
  }
}

async function toggleMicOnce() {
  if (state.useMediaRecorderFallback) {
    await toggleDirectAudioRecording();
    return;
  }

  if (!state.recognition) state.recognition = initSpeechRecognition();
  if (!state.recognition) {
    await toggleDirectAudioRecording();
    return;
  }

  if (state.isRecording) {
    state.recognition.stop();
    stopMicMeter();
    return;
  }

  // Solicita permissão real do microfone e liga o medidor de volume antes de ouvir
  try {
    await startMicMeter();
  } catch (err) {
    showToast(`Permissão de microfone negada ou sem microfone: ${err.message}`, "warn");
    setOrbState("", "BLOQUEADO", "Libere o microfone no navegador (ícone ao lado da URL)");
    return;
  }

  state.recognition.continuous = false;
  try {
    state.recognition.start();
  } catch (err) {
    stopMicMeter();
    showToast(`Não foi possível iniciar escuta: ${err.message}`, "warn");
  }
}

async function toggleWakeWordMode() {
  if (!state.recognition) state.recognition = initSpeechRecognition();
  if (!state.recognition) {
    showToast("Escuta contínua estilo Alexa ('Kairós') requer Google Chrome ou Edge.", "warn");
    return;
  }

  state.wakeWordMode = !state.wakeWordMode;
  state.wakeArmedUntil = 0;
  updateWakeWordBtn();

  if (state.wakeWordMode) {
    // Escuta contínua usa Web Speech nativo automaticamente (independente do botão Áudio IA)
    try {
      await startMicMeter();
    } catch (err) {
      state.wakeWordMode = false;
      updateWakeWordBtn();
      showToast(`Permita o microfone no navegador: ${err.message}`, "warn");
      return;
    }
    state.recognition.continuous = true;
    playWakeChime();
    showToast('Modo "Kairós" estilo Alexa ativado! Diga "Kairós" ou "Kairós, qual é o clima?"');
    try { state.recognition.start(); } catch (_) {}
  } else {
    try { state.recognition.stop(); } catch (_) {}
    stopMicMeter();
    setOrbState("", "PRONTO", "Clique no núcleo ou use o microfone para falar");
  }
}

// ------------------------------------------------------------------
// Data Refreshers (Health, PC, Memories, Reminders, Routines, Safety)
// ------------------------------------------------------------------
async function refreshHealth() {
  try {
    const h = await api("/api/health");
    $("#pill-llm").textContent = `IA: ${h.llm_mode} (${h.llm_model})`;
    $("#pill-memory").textContent = `Memória: ${h.memory.memory_mode}`;
    $("#pill-drive").textContent = h.gdrive.configured ? "Drive: conectado" : "Drive: aguardando pasta";
  } catch (_) {}
}

async function refreshPC() {
  try {
    const pc = await api("/api/pc/status");
    $("#pc-host").textContent = pc.hostname || pc.os;
    $("#m-cpu").textContent = `${pc.cpu_percent}%`;
    $("#bar-cpu").style.width = `${pc.cpu_percent}%`;
    $("#m-ram").textContent = `${pc.memory_percent}% (${pc.memory_used_gb}/${pc.memory_total_gb} GB)`;
    $("#bar-ram").style.width = `${pc.memory_percent}%`;
    $("#m-disk").textContent = `${pc.disk_percent}% (${pc.disk_free_gb} GB livres)`;
    $("#bar-disk").style.width = `${pc.disk_percent}%`;
    $("#m-battery").textContent =
      pc.battery_percent !== null
        ? `Bateria: ${pc.battery_percent}% ${pc.battery_plugged ? "⚡" : ""}`
        : "Energia: AC / Desktop";
    $("#m-uptime").textContent = `Ligado: ${pc.uptime_hours}h`;
  } catch (_) {}
}

async function refreshMemories() {
  const q = encodeURIComponent($("#mem-search").value.trim());
  const type = encodeURIComponent($("#mem-filter").value);
  const url = `/api/memories?q=${q}${type ? `&type=${type}` : ""}`;
  try {
    const data = await api(url);
    const list = $("#memory-list");
    list.innerHTML = "";
    if (!data.memories.length) {
      list.innerHTML = '<p class="muted small">Nenhuma lição ou nota encontrada ainda. Crie a primeira acima ou fale no chat!</p>';
      return;
    }
    data.memories.forEach((m) => {
      const card = document.createElement("div");
      card.className = "item-card";
      const tags = (m.tags || []).map((t) => `#${t}`).join(" ");
      card.innerHTML = `
        <div class="item-top">
          <span class="item-title">${escapeHtml(m.title)}</span>
          <span class="badge">${escapeHtml(m.type)}</span>
        </div>
        <p class="item-body">${escapeHtml((m.content || "").slice(0, 180))}${(m.content || "").length > 180 ? "..." : ""}</p>
        <div class="item-top" style="margin-top:6px;">
          <span class="muted small mono">${escapeHtml(tags || m.origin || "local")}</span>
          <span class="badge ${m.synced_remote ? "ok" : "warn"}">${m.synced_remote ? "remoto" : "local"}</span>
        </div>
      `;
      list.appendChild(card);
    });
  } catch (_) {}
}

async function refreshRoutines() {
  try {
    const data = await api("/api/routines");
    const list = $("#routines-list");
    list.innerHTML = "";
    data.routines.forEach((r) => {
      const card = document.createElement("div");
      card.className = "item-card";
      card.innerHTML = `
        <div class="item-top">
          <span class="item-title">${escapeHtml(r.name)}</span>
          <span class="badge ${r.enabled ? "ok" : ""}">${escapeHtml(r.schedule_time || "manual")}</span>
        </div>
        <p class="item-body">${escapeHtml(r.description)}</p>
        <div class="btn-row">
          <button class="mini-btn ok" data-run="${escapeHtml(r.slug)}">▶ Executar agora</button>
          <button class="mini-btn" data-toggle="${escapeHtml(r.slug)}" data-enabled="${r.enabled ? "1" : "0"}">
            ${r.enabled ? "Pausar" : "Ativar"}
          </button>
        </div>
      `;
      list.appendChild(card);
    });

    list.querySelectorAll("[data-run]").forEach((btn) => {
      btn.addEventListener("click", () => runRoutine(btn.dataset.run));
    });
    list.querySelectorAll("[data-toggle]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const next = btn.dataset.enabled !== "1";
        await api(`/api/routines/${btn.dataset.toggle}`, {
          method: "PATCH",
          body: JSON.stringify({ enabled: next }),
        });
        refreshRoutines();
      });
    });
  } catch (_) {}
}

async function runRoutine(slug) {
  setOrbState("thinking", "ROTINA", `Executando ${slug}...`);
  showToast(`Executando rotina "${slug}"...`);
  try {
    const res = await api(`/api/routines/${slug}/run`, { method: "POST" });
    if (res.result && res.result.reply) {
      appendMessage("assistant", `[Rotina: ${res.routine.name}]\n${res.result.reply}`, res.result.tools_used);
      speakFallbackBrowser(res.result.reply);
    }
    refreshRoutines();
    refreshActivity();
  } catch (err) {
    showToast(`Erro na rotina: ${err.message}`, "warn");
  } finally {
    setOrbState("", "PRONTO", "Clique no núcleo ou use o microfone para falar");
  }
}

async function refreshReminders() {
  try {
    const data = await api("/api/reminders?status=pending");
    const list = $("#reminders-list");
    list.innerHTML = "";
    if (!data.reminders.length) {
      list.innerHTML = '<p class="muted small">Nenhum lembrete pendente.</p>';
      return;
    }
    data.reminders.forEach((r) => {
      const dt = new Date(r.due_at).toLocaleString("pt-BR", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });
      const card = document.createElement("div");
      card.className = "item-card";
      card.innerHTML = `
        <div class="item-top">
          <span class="item-title">${escapeHtml(r.title)}</span>
          <span class="badge">${escapeHtml(dt)}</span>
        </div>
        <div class="btn-row">
          <button class="mini-btn ok" data-done="${escapeHtml(r.id)}">✓ Concluir</button>
          <button class="mini-btn danger" data-cancel="${escapeHtml(r.id)}">✕ Cancelar</button>
        </div>
      `;
      list.appendChild(card);
    });

    list.querySelectorAll("[data-done]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        await api(`/api/reminders/${btn.dataset.done}`, { method: "PATCH", body: JSON.stringify({ status: "completed" }) });
        refreshReminders();
      });
    });
    list.querySelectorAll("[data-cancel]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        await api(`/api/reminders/${btn.dataset.cancel}`, { method: "PATCH", body: JSON.stringify({ status: "cancelled" }) });
        refreshReminders();
      });
    });
  } catch (_) {}
}

async function refreshSafety() {
  try {
    const data = await api("/api/safety/pending");
    const pending = data.pending || [];
    $("#safety-count").textContent = String(pending.length);
    const list = $("#safety-list");
    list.innerHTML = "";
    if (!pending.length) {
      list.innerHTML = '<p class="muted small">Nenhuma ação aguardando confirmação.</p>';
      return;
    }
    pending.forEach((a) => {
      const card = document.createElement("div");
      card.className = "item-card";
      card.innerHTML = `
        <div class="item-title">${escapeHtml(a.summary)}</div>
        <div class="btn-row">
          <button class="mini-btn ok" data-approve="${escapeHtml(a.id)}">✓ Aprovar</button>
          <button class="mini-btn danger" data-reject="${escapeHtml(a.id)}">✕ Recusar</button>
        </div>
      `;
      list.appendChild(card);
    });

    list.querySelectorAll("[data-approve]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const res = await api(`/api/safety/${btn.dataset.approve}/approve`, { method: "POST" });
        showToast("Ação aprovada e executada!");
        appendMessage("system", `Ação aprovada: ${res.action.summary}`);
        refreshSafety();
      });
    });
    list.querySelectorAll("[data-reject]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        await api(`/api/safety/${btn.dataset.reject}/reject`, { method: "POST" });
        showToast("Ação recusada.", "warn");
        refreshSafety();
      });
    });
  } catch (_) {}
}

async function refreshActivity() {
  try {
    const data = await api("/api/activity?limit=20");
    const list = $("#activity-list");
    list.innerHTML = "";
    const items = data.logs || [];
    if (!items.length) {
      list.innerHTML = '<p class="muted small">Sem eventos registrados ainda.</p>';
      return;
    }
    items.forEach((item) => {
      const ts = new Date(item.created_at).toLocaleTimeString("pt-BR", { hour: "2-digit", minute: "2-digit", second: "2-digit" });
      const card = document.createElement("div");
      card.className = "item-card";
      card.innerHTML = `
        <div class="item-top">
          <span class="badge">${escapeHtml(item.event_type)}</span>
          <span class="mono small muted">${escapeHtml(ts)}</span>
        </div>
        <div class="item-body">${escapeHtml(item.summary)}</div>
      `;
      list.appendChild(card);
    });
  } catch (_) {}
}

async function loadConversationHistory() {
  try {
    const data = await api("/api/conversations?limit=25");
    if (!data.messages.length) {
      appendMessage(
        "assistant",
        "E aí, Tiago! Eu sou o K.A.I.R.O.S. — pronto pra organizar suas lições de projetos, monitorar o PC e cuidar dos seus lembretes. Pode digitar ou clicar no núcleo pra falar comigo!"
      );
      return;
    }
    data.messages.forEach((m) => {
      appendMessage(m.role, m.content, m.metadata?.tools_used || []);
    });
  } catch (_) {}
}

// ------------------------------------------------------------------
// WebSocket Live Stream
// ------------------------------------------------------------------
function connectWebSocket() {
  const proto = location.protocol === "https:" ? "wss:" : "ws:";
  const ws = new WebSocket(`${proto}//${location.host}/ws`);
  state.ws = ws;

  ws.onopen = () => $("#ws-dot").classList.add("online");
  ws.onclose = () => {
    $("#ws-dot").classList.remove("online");
    setTimeout(connectWebSocket, 3000);
  };

  ws.onmessage = (event) => {
    try {
      const msg = JSON.parse(event.data);
      if (msg.type === "proactive_alert") {
        showToast(`🔔 ${msg.summary}`, "warn");
        appendMessage("system", `🔔 ${msg.summary}`);
        if (msg.data?.speak) speakFallbackBrowser(msg.summary);
        refreshReminders();
        refreshActivity();
      } else if (msg.type === "confirmation_needed") {
        showToast(`⚠️ Aprovação necessária: ${msg.summary}`, "warn");
        refreshSafety();
      } else if (msg.type === "routine_result") {
        showToast(`⚡ ${msg.summary}`);
        refreshActivity();
      } else if (msg.type === "memory_saved") {
        refreshMemories();
      }
    } catch (_) {}
  };
}

function escapeHtml(str) {
  return String(str || "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

// ------------------------------------------------------------------
// Event Wiring & Bootstrap
// ------------------------------------------------------------------
function bindEvents() {
  $("#chat-form").addEventListener("submit", (e) => {
    e.preventDefault();
    sendMessage($("#chat-input").value);
  });

  $("#btn-mic").addEventListener("click", toggleMicOnce);
  $("#orb-trigger").addEventListener("click", toggleMicOnce);
  $("#btn-test-mic").addEventListener("click", toggleTestMic);
  $("#mic-select").addEventListener("change", (e) => {
    state.selectedMicId = e.target.value;
    localStorage.setItem("kairos_mic_id", state.selectedMicId);
    if (state.isTestingMic) {
      toggleTestMic().then(() => toggleTestMic());
    }
    showToast("Microfone atualizado! Clique em Testar para conferir o nível.");
  });
  $("#btn-wakeword").addEventListener("click", toggleWakeWordMode);
  $("#btn-stt-mode").addEventListener("click", () => {
    state.useMediaRecorderFallback = !state.useMediaRecorderFallback;
    if (state.useMediaRecorderFallback && state.wakeWordMode) {
      state.wakeWordMode = false;
      updateWakeWordBtn();
      try { state.recognition?.stop(); } catch (_) {}
      stopMicMeter();
    }
    updateSttModeBtn();
    showToast(
      state.useMediaRecorderFallback
        ? "Modo Áudio IA ativado: clique no núcleo para gravar, clique novamente para enviar à IA."
        : "Modo Navegador ativado: transcrição instantânea pelo Chrome/Edge."
    );
  });

  $("#btn-toggle-voice").addEventListener("click", () => {
    state.voiceEnabled = !state.voiceEnabled;
    const btn = $("#btn-toggle-voice");
    btn.classList.toggle("active", state.voiceEnabled);
    btn.textContent = state.voiceEnabled ? "🔊 Voz: ON" : "🔇 Voz: OFF";
  });

  $("#btn-sync").addEventListener("click", syncWithSupabase);

  $("#btn-logout").addEventListener("click", async () => {
    await api("/api/auth/logout", { method: "POST" });
    if (state.ws) {
      try { state.ws.close(); } catch (_) {}
    }
    showLoginOverlay("Sessão encerrada.");
  });

  $("#login-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const pwd = $("#login-password").value;
    $("#login-error").textContent = "";
    try {
      const resp = await fetch("/api/auth/login", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        credentials: "same-origin",
        body: JSON.stringify({ password: pwd }),
      });
      if (!resp.ok) {
        const data = await resp.json().catch(() => ({}));
        $("#login-error").textContent = data.detail || "Senha inválida.";
        return;
      }
      $("#login-password").value = "";
      hideLoginOverlay();
      $("#btn-logout").classList.remove("hidden");
      showToast("Núcleo K.A.I.R.O.S. desbloqueado!");
      await bootstrapDashboard();
    } catch (err) {
      $("#login-error").textContent = `Erro ao autenticar: ${err.message}`;
    }
  });

  $$(".chip[data-prompt]").forEach((chip) => {
    chip.addEventListener("click", () => sendMessage(chip.dataset.prompt));
  });
  $("#btn-quick-briefing").addEventListener("click", () => runRoutine("briefing-matinal"));

  $$(".tab").forEach((tab) => {
    tab.addEventListener("click", () => {
      $$(".tab").forEach((t) => t.classList.remove("active"));
      $$(".tab-content").forEach((c) => c.classList.remove("active"));
      tab.classList.add("active");
      $(`#${tab.dataset.tab}`).classList.add("active");
    });
  });

  $("#mem-search").addEventListener("input", refreshMemories);
  $("#mem-filter").addEventListener("change", refreshMemories);

  $("#mem-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const tags = $("#mem-tags")
      .value.split(",")
      .map((t) => t.trim())
      .filter(Boolean);
    await api("/api/memories", {
      method: "POST",
      body: JSON.stringify({
        title: $("#mem-title").value.trim(),
        type: $("#mem-type").value,
        tags,
        content: $("#mem-content").value.trim(),
      }),
    });
    $("#mem-form").reset();
    showToast("Lição salva na base ai-memory!");
    refreshMemories();
  });

  $("#rem-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    await api("/api/reminders", {
      method: "POST",
      body: JSON.stringify({
        title: $("#rem-title").value.trim(),
        in_minutes: Number($("#rem-mins").value || 15),
        recurrence: $("#rem-rec").value,
      }),
    });
    $("#rem-form").reset();
    showToast("Lembrete criado! O K.A.I.R.O.S. vai te avisar na hora certa.");
    refreshReminders();
  });
}

let pcIntervalId = null;

async function bootstrapDashboard() {
  connectWebSocket();
  refreshHealth();
  refreshPC();
  refreshMemories();
  refreshRoutines();
  refreshReminders();
  refreshSafety();
  refreshActivity();
  $("#chat-messages").innerHTML = "";
  loadConversationHistory();
  if (!pcIntervalId) {
    pcIntervalId = setInterval(refreshPC, 5000);
  }
}

window.addEventListener("DOMContentLoaded", async () => {
  bindEvents();
  updateSttModeBtn();
  populateMicList();
  try {
    const auth = await api("/api/auth/status");
    if (auth.auth_required) {
      if (!auth.authenticated) {
        showLoginOverlay();
        return;
      }
      $("#btn-logout").classList.remove("hidden");
    }
  } catch (_) {}
  await bootstrapDashboard();
});
