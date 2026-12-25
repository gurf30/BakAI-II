/**
 * BakAI-II Agent Two-Way Voice Conversation Module
 * Enhances #aiDrawer in index.html, portal_advanced.html, and standalone chat.html:
 * - Hybrid STT: Server Gemini AI transcription (with VAD silence stop + safe MediaRecorder MIME) OR Live Browser SpeechRecognition
 * - Mobile-safe SpeechRecognition (no late-onresult corruption after submit, single-utterance mode on Android/iOS)
 * - Mobile-unlocked SpeechSynthesis TTS (gesture unlock, strong utterance ref against GC, chunk watchdog + Chrome keepalive)
 * - Hands-free "Voice Call" loop across both drawers and standalone /app/chat/ window
 */
(function (global) {
  'use strict';

  const SpeechRecognitionCls = global.SpeechRecognition || global.webkitSpeechRecognition || null;
  const TTS_STORAGE_KEY = 'bakai_agent_auto_tts';
  const STT_MODE_KEY = 'bakai_voice_stt_mode'; // 'ai' | 'live'
  const IS_MOBILE = /Android|iPhone|iPad|iPod/i.test(navigator.userAgent || '');

  let opts = {
    getFarmId: () => localStorage.getItem('bakai_active_farm') || '0320013',
    getAuthHeaders: (extra) => extra || {},
    onSendQuestion: () => {},
  };

  let callMode = false;
  let autoSpeak = localStorage.getItem(TTS_STORAGE_KEY) === '1';
  let sttMode = localStorage.getItem(STT_MODE_KEY) || ((IS_MOBILE || !SpeechRecognitionCls) ? 'ai' : 'live');
  let recState = 'idle'; // 'idle' | 'starting' | 'listening' | 'transcribing'
  let isSpeaking = false;
  let activeSpeechStop = null;
  let mediaRecorder = null;
  let recChunks = [];
  let silenceTimer = null;
  let pttHolding = false;
  let pttPressAt = 0;
  let pttDownHandled = false;
  let pttAbortOnRelease = false;
  let audioCtx = null;
  let speechQueueRunId = 0;
  let ttsUnlocked = false;
  let activeUtterance = null;
  let ttsWatchdogTimer = null;
  let ttsKeepAliveTimer = null;

  function getUiLangCode() {
    const l = (localStorage.getItem('bakai_ui_lang') || 'he').toLowerCase();
    return { he: 'he-IL', en: 'en-US', th: 'th-TH', ml: 'ml-IN' }[l] || 'he-IL';
  }

  function isChatSurfaceActive() {
    const d = document.getElementById('aiDrawer');
    if (!d) return false;
    return d.classList.contains('open') || d.dataset.standalone === '1';
  }

  function isChatSendingBusy() {
    if (global.__bakaiChatSending) return true;
    const btn = document.getElementById('aiSendBtn');
    return !!(btn && btn.disabled);
  }

  function unlockTtsInGesture() {
    if (!('speechSynthesis' in global)) return;
    try {
      const voices = global.speechSynthesis.getVoices ? global.speechSynthesis.getVoices() : [];
      if (ttsUnlocked && voices.length) return;
      const u = new SpeechSynthesisUtterance(' ');
      u.volume = 0;
      u.rate = 2;
      u.lang = getUiLangCode();
      u.onend = () => { ttsUnlocked = true; };
      u.onerror = () => {};
      global.speechSynthesis.speak(u);
      ttsUnlocked = true;
    } catch {}
  }

  function pickVoiceForLang(langCode) {
    if (!('speechSynthesis' in global) || !global.speechSynthesis.getVoices) return null;
    try {
      const voices = global.speechSynthesis.getVoices() || [];
      if (!voices.length) return null;
      const prefix = String(langCode || 'he-IL').split('-')[0].toLowerCase();
      return (
        voices.find(v => (v.lang || '').toLowerCase() === langCode.toLowerCase()) ||
        voices.find(v => (v.lang || '').toLowerCase().startsWith(prefix)) ||
        null
      );
    } catch {
      return null;
    }
  }

  function injectCssOnce() {
    if (document.getElementById('bakaiAgentVoiceCss')) return;
    const style = document.createElement('style');
    style.id = 'bakaiAgentVoiceCss';
    style.textContent = `
      .bav-controls-strip {
        padding: 7px 16px; border-bottom: 1px solid var(--border, #D6DFEA);
        background: #F4F7FC; display: flex; flex-wrap: wrap; align-items: center;
        justify-content: space-between; gap: 6px;
      }
      .bav-btn {
        display: inline-flex; align-items: center; gap: 5px; border-radius: 999px;
        padding: 5px 11px; font-size: 12px; font-weight: 800; cursor: pointer;
        border: 1px solid #B6C7DE; background: #fff; color: #1B365D; font-family: inherit;
      }
      .bav-btn:hover { background: #E7EEF6; }
      .bav-btn.active { background: #1B365D; color: #fff; border-color: #1B365D; }
      .bav-btn.call-active { background: #15803d; color: #fff; border-color: #15803d; animation: bavPulse 1.6s infinite; }
      .bav-btn.stop-spk { background: #fee2e2; color: #b91c1c; border-color: #fecaca; }
      .bav-mic-btn {
        width: 42px; height: 42px; border-radius: 50%; flex-shrink: 0;
        border: 1.5px solid #B6C7DE; background: #fff; color: #1B365D;
        display: inline-flex; align-items: center; justify-content: center;
        cursor: pointer; touch-action: none; user-select: none;
      }
      .bav-mic-btn.listening { background: #dc2626; color: #fff; border-color: #dc2626; animation: bavPulse 1.1s infinite; }
      .bav-mic-btn.busy { background: #f59e0b; color: #fff; border-color: #f59e0b; }
      .bav-status-bar {
        padding: 6px 16px; background: #EFF4FA; border-top: 1px solid #D6DFEA;
        font-size: 12px; font-weight: 700; color: #1B365D;
        display: none; align-items: center; justify-content: space-between; gap: 8px;
      }
      .bav-status-bar.open { display: flex; }
      @keyframes bavPulse {
        0% { box-shadow: 0 0 0 0 rgba(37, 99, 235, 0.35); }
        70% { box-shadow: 0 0 0 8px rgba(37, 99, 235, 0); }
        100% { box-shadow: 0 0 0 0 rgba(37, 99, 235, 0); }
      }
    `;
    document.head.appendChild(style);
  }

  function prepareSpeechText(rawMd) {
    let s = String(rawMd || '').trim();
    if (!s) return '';
    s = s.replace(/\[([^\]]+)\]\([^)]+\)/g, '$1');
    const outLines = [];
    let skippedTableNotice = false;
    for (const line of s.split('\n')) {
      const t = line.trim();
      if (t.startsWith('|') && t.endsWith('|')) {
        if (!skippedTableNotice) {
          outLines.push('הפירוט המלא מוצג בטבלה שעל המסך.');
          skippedTableNotice = true;
        }
        continue;
      }
      outLines.push(line);
    }
    s = outLines.join('\n');
    s = s.replace(/#(\d{2,6})\b/g, 'פרה $1');
    s = s.replace(/[`*_~>#]/g, ' ');
    s = s.replace(/[\u{1F300}-\u{1FAFF}\u{2600}-\u{27BF}]/gu, ' ');
    s = s.replace(/\s+/g, ' ').trim();
    return s;
  }

  function splitSpeechChunks(text, maxLen = 190) {
    if (!text || text.length <= maxLen) return text ? [text] : [];
    const chunks = [];
    let rest = text;
    while (rest.length > maxLen) {
      let cut = -1;
      for (const sep of ['. ', '! ', '? ', ' · ', '; ', ', ', ' ']) {
        const idx = rest.lastIndexOf(sep, maxLen);
        if (idx > 40) { cut = idx + sep.length; break; }
      }
      if (cut <= 0) cut = maxLen;
      chunks.push(rest.slice(0, cut).trim());
      rest = rest.slice(cut).trim();
    }
    if (rest) chunks.push(rest);
    return chunks.filter(Boolean);
  }

  function updateUi(customStatus) {
    global.__bakaiVoiceCallActive = callMode;
    const micBtn = document.getElementById('bavMicBtn');
    if (micBtn) {
      const activeRec = recState === 'listening' || recState === 'starting';
      micBtn.className = 'bav-mic-btn' + (activeRec ? ' listening' : recState === 'transcribing' ? ' busy' : '');
      micBtn.title = activeRec ? 'עצור הקלטה ושלח' : 'דבר עם סוכן בקאי (לחיצה קצרה או החזקה רצופה)';
    }
    const callBtn = document.getElementById('bavCallModeBtn');
    if (callBtn) {
      callBtn.className = 'bav-btn' + (callMode ? ' call-active' : '');
      callBtn.textContent = callMode ? '📞 שיחה קולית פעילה (לחץ לסיום)' : '📞 התחל שיחה קולית';
    }
    const ttsBtn = document.getElementById('bavTtsToggleBtn');
    if (ttsBtn) {
      ttsBtn.className = 'bav-btn' + (autoSpeak ? ' active' : '');
      ttsBtn.textContent = autoSpeak ? '🔊 הקראה: פעיל' : '🔇 הקראה: כבוי';
    }
    const sttBtn = document.getElementById('bavSttModeBtn');
    if (sttBtn) {
      const effectiveAi = sttMode === 'ai' || !SpeechRecognitionCls;
      sttBtn.className = 'bav-btn' + (effectiveAi ? ' active' : '');
      sttBtn.textContent = effectiveAi ? '🎙️ תמלול: AI מדויק' : '⚡ תמלול: חי';
      sttBtn.title = 'לחץ להחלפה בין תמלול Gemini מדויק לבין זיהוי דפדפן חי';
    }
    const stopSpkBtn = document.getElementById('bavStopSpeakBtn');
    if (stopSpkBtn) stopSpkBtn.style.display = isSpeaking ? 'inline-flex' : 'none';

    const bar = document.getElementById('bavStatusBar');
    const lbl = document.getElementById('bavStatusTxt');
    if (bar && lbl) {
      let msg = customStatus || '';
      if (!msg) {
        if (recState === 'starting') msg = '🎙️ פותח מיקרופון...';
        else if (recState === 'listening') msg = pttHolding ? '🎙️ מקליט... שחרר בסיום הדיבור לשליחה' : '🎙️ מקשיב... דבר כעת (יישלח אוטומטית בסיום)';
        else if (recState === 'transcribing') msg = '⏳ מתמלל דיבור ושולח לבקאי...';
        else if (isSpeaking) msg = '🔊 בקאי משיב בקול...';
        else if (callMode && isChatSendingBusy()) msg = '⏳ בקאי בודק נתונים... יענה בקול בעוד רגע';
        else if (callMode) msg = '📞 שיחה קולית פתוחה — לחץ על המיקרופון או דבר';
      }
      lbl.textContent = msg;
      bar.classList.toggle('open', !!msg);
    }
  }

  function clearTtsTimers() {
    if (ttsWatchdogTimer) { clearTimeout(ttsWatchdogTimer); ttsWatchdogTimer = null; }
    if (ttsKeepAliveTimer) { clearInterval(ttsKeepAliveTimer); ttsKeepAliveTimer = null; }
  }

  function stopSpeaking() {
    speechQueueRunId++;
    isSpeaking = false;
    activeUtterance = null;
    clearTtsTimers();
    try { if ('speechSynthesis' in global) global.speechSynthesis.cancel(); } catch {}
    updateUi();
  }

  function speakText(rawMd, { autoListenAfter = false } = {}) {
    if (!('speechSynthesis' in global)) {
      if (autoListenAfter && callMode && isChatSurfaceActive()) setTimeout(() => startListening(), 300);
      return;
    }
    const clean = prepareSpeechText(rawMd);
    if (!clean) {
      if (autoListenAfter && callMode && isChatSurfaceActive()) setTimeout(() => startListening(), 300);
      return;
    }
    stopSpeaking();
    const runId = speechQueueRunId;
    const chunks = splitSpeechChunks(clean, 185);
    if (!chunks.length) {
      if (autoListenAfter && callMode && isChatSurfaceActive()) setTimeout(() => startListening(), 300);
      return;
    }
    isSpeaking = true;
    updateUi();

    const lang = getUiLangCode();
    const voice = pickVoiceForLang(lang);
    let idx = 0;

    // Periodic Chrome keepalive prevents synthesis freeze on longer replies
    ttsKeepAliveTimer = setInterval(() => {
      if (runId !== speechQueueRunId || !isSpeaking) { clearTtsTimers(); return; }
      try {
        if (global.speechSynthesis.paused) global.speechSynthesis.resume();
      } catch {}
    }, 3500);

    const finishSpeechLoop = () => {
      if (runId !== speechQueueRunId) return;
      clearTtsTimers();
      activeUtterance = null;
      isSpeaking = false;
      updateUi();
      if (autoListenAfter && callMode && isChatSurfaceActive()) {
        setTimeout(() => { if (callMode && recState === 'idle' && !isChatSendingBusy()) startListening(); }, 350);
      }
    };

    const speakNext = () => {
      if (runId !== speechQueueRunId) return;
      clearTimeout(ttsWatchdogTimer);
      if (idx >= chunks.length) {
        finishSpeechLoop();
        return;
      }
      const chunk = chunks[idx++];
      const u = new SpeechSynthesisUtterance(chunk);
      activeUtterance = u; // Prevent Chrome GC from silently killing utterance before onend
      u.lang = lang;
      if (voice) u.voice = voice;
      u.rate = 1.03;

      let advanced = false;
      const advance = () => {
        if (advanced || runId !== speechQueueRunId) return;
        advanced = true;
        clearTimeout(ttsWatchdogTimer);
        speakNext();
      };
      u.onend = advance;
      u.onerror = () => {
        // If voice synthesis errored on this chunk, don't freeze Voice Call forever
        advance();
      };
      const maxChunkMs = Math.max(8500, Math.min(24000, chunk.length * 165));
      ttsWatchdogTimer = setTimeout(advance, maxChunkMs);

      try {
        global.speechSynthesis.speak(u);
      } catch {
        finishSpeechLoop();
      }
    };
    speakNext();
  }

  function clearSilenceTimer() {
    if (silenceTimer) { clearTimeout(silenceTimer); silenceTimer = null; }
  }

  function stopListening() {
    clearSilenceTimer();
    pttHolding = false;
    pttAbortOnRelease = false;
    if (activeSpeechStop) { activeSpeechStop(); return true; }
    if (mediaRecorder && mediaRecorder.state === 'recording') {
      try { mediaRecorder.stop(); } catch {}
      return true;
    }
    if (recState === 'starting') {
      pttAbortOnRelease = true;
      return true;
    }
    return false;
  }

  function submitTranscribedQuestion(text) {
    const clean = String(text || '').trim();
    const inp = document.getElementById('aiQuestion');
    if (!clean || !inp) {
      if (callMode && isChatSurfaceActive()) {
        updateUi('לא זוהה דיבור ברור — נסה לדבר שוב');
      }
      return;
    }
    inp.value = clean;
    if (typeof opts.onSendQuestion === 'function') opts.onSendQuestion();
    updateUi();
  }

  function startRealtimeStt() {
    let finalTxt = '';
    let latestInterim = '';
    let stopped = false;
    const rec = new SpeechRecognitionCls();
    rec.lang = getUiLangCode();
    rec.continuous = !IS_MOBILE; // Single-utterance mode prevents Android Chrome duplication/hangs
    rec.interimResults = true;

    const detachHandlers = () => {
      rec.onresult = null;
      rec.onerror = null;
      rec.onend = null;
    };

    const finish = () => {
      if (stopped) return;
      stopped = true;
      clearSilenceTimer();
      activeSpeechStop = null;
      detachHandlers(); // Prevent trailing Android Chrome events from re-populating #aiQuestion after send() clears it
      try { rec.stop(); } catch {}
      recState = 'idle';
      const combined = (finalTxt || latestInterim || '').trim();
      updateUi();
      submitTranscribedQuestion(combined);
    };

    activeSpeechStop = finish;
    rec.onresult = (ev) => {
      if (stopped) return;
      let f = '', inter = '';
      for (let i = 0; i < ev.results.length; i++) {
        const res = ev.results[i];
        if (res.isFinal) f += ' ' + res[0].transcript;
        else inter += ' ' + res[0].transcript;
      }
      finalTxt = f.trim();
      latestInterim = inter.trim();
      const preview = [finalTxt, latestInterim].filter(Boolean).join(' ').trim();
      const inp = document.getElementById('aiQuestion');
      if (!stopped && inp && preview) inp.value = preview;
      clearSilenceTimer();
      if (!pttHolding) {
        silenceTimer = setTimeout(finish, IS_MOBILE ? 1400 : 1800);
      }
    };
    rec.onerror = (ev) => {
      if (stopped) return;
      if (ev.error === 'not-allowed' || ev.error === 'service-not-allowed') {
        stopped = true;
        activeSpeechStop = null;
        detachHandlers();
        recState = 'idle';
        callMode = false;
        updateUi('יש לאשר גישה למיקרופון בדפדפן');
        return;
      }
      if (!finalTxt && !latestInterim) {
        stopped = true;
        activeSpeechStop = null;
        detachHandlers();
        try { rec.stop(); } catch {}
        recState = 'idle';
        startAudioFallbackStt();
      } else {
        finish();
      }
    };
    rec.onend = () => { if (!stopped) finish(); };

    try {
      rec.start();
      recState = 'listening';
      updateUi();
      if (pttAbortOnRelease) { pttAbortOnRelease = false; setTimeout(finish, 150); }
      else if (!pttHolding) silenceTimer = setTimeout(finish, 8000);
    } catch {
      recState = 'idle';
      startAudioFallbackStt();
    }
  }

  function pickSupportedAudioMime() {
    if (typeof MediaRecorder === 'undefined' || typeof MediaRecorder.isTypeSupported !== 'function') return '';
    const candidates = [
      'audio/webm;codecs=opus',
      'audio/webm',
      'audio/mp4',
      'audio/ogg;codecs=opus',
    ];
    for (const m of candidates) {
      try { if (MediaRecorder.isTypeSupported(m)) return m; } catch {}
    }
    return '';
  }

  async function startAudioFallbackStt() {
    if (recState !== 'idle') return;
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      recState = 'idle';
      updateUi('הדפדפן אינו תומך בהקלטת מיקרופון');
      return;
    }
    recState = 'starting';
    updateUi();
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      const mime = pickSupportedAudioMime();
      mediaRecorder = mime ? new MediaRecorder(stream, { mimeType: mime }) : new MediaRecorder(stream);
      recChunks = [];
      let speechHeard = false;
      let lastVoiceAt = Date.now();
      let silenceMonitorId = null;
      let maxDurationTimer = null;

      try {
        const AC = global.AudioContext || global.webkitAudioContext;
        if (AC) {
          audioCtx = new AC();
          const src = audioCtx.createMediaStreamSource(stream);
          const analyser = audioCtx.createAnalyser();
          analyser.fftSize = 512;
          src.connect(analyser);
          const buf = new Uint8Array(analyser.fftSize);
          const startedAt = Date.now();
          silenceMonitorId = setInterval(() => {
            if (!mediaRecorder || mediaRecorder.state !== 'recording') return;
            analyser.getByteTimeDomainData(buf);
            let sum = 0;
            for (let i = 0; i < buf.length; i++) { const v = (buf[i] - 128) / 128; sum += v * v; }
            const rms = Math.sqrt(sum / buf.length);
            if (rms > 0.02) { speechHeard = true; lastVoiceAt = Date.now(); }
            if (!pttHolding && Date.now() - startedAt > 1500) {
              const limit = speechHeard ? 1600 : 5500;
              if (Date.now() - lastVoiceAt >= limit) stopListening();
            }
          }, 140);
        }
      } catch {}

      mediaRecorder.ondataavailable = (e) => { if (e.data && e.data.size > 0) recChunks.push(e.data); };
      mediaRecorder.onstop = async () => {
        if (silenceMonitorId) clearInterval(silenceMonitorId);
        if (maxDurationTimer) clearTimeout(maxDurationTimer);
        if (audioCtx) { try { audioCtx.close(); } catch {} audioCtx = null; }
        stream.getTracks().forEach((t) => t.stop());
        const recMime = (mediaRecorder && mediaRecorder.mimeType) || mime || 'audio/webm';
        const blob = new Blob(recChunks, { type: recMime });
        if (blob.size < 500 || (!speechHeard && audioCtx === null && blob.size < 900)) {
          recState = 'idle';
          updateUi(callMode ? 'לא זוהה דיבור — לחץ על המיקרופון ודבר' : '');
          return;
        }
        recState = 'transcribing';
        updateUi();
        const reader = new FileReader();
        reader.onloadend = async () => {
          try {
            const farmId = opts.getFarmId();
            const ctrl = typeof AbortController !== 'undefined' ? new AbortController() : null;
            const timer = ctrl ? setTimeout(() => ctrl.abort(), 30000) : null;
            const res = await fetch(`/api/farms/${encodeURIComponent(farmId)}/chat/transcribe`, {
              method: 'POST',
              credentials: 'same-origin',
              signal: ctrl ? ctrl.signal : undefined,
              headers: opts.getAuthHeaders({ 'Content-Type': 'application/json' }),
              body: JSON.stringify({
                audio_base64: reader.result,
                mime_type: blob.type || recMime,
                lang: (localStorage.getItem('bakai_ui_lang') || 'he').toLowerCase(),
              }),
            });
            if (timer) clearTimeout(timer);
            const data = await res.json().catch(() => ({}));
            recState = 'idle';
            updateUi();
            if (res.ok && data.text) {
              submitTranscribedQuestion(data.text);
            } else if (res.ok && !data.text) {
              updateUi('לא זוהה דיבור ברור — נסה לדבר שוב');
            } else {
              updateUi('לא הצלחתי לתמלל כעת — נסה לדבר שוב');
            }
          } catch (_) {
            recState = 'idle';
            updateUi('התמלול נקטע — לחץ על המיקרופון ודבר שוב');
          }
        };
        reader.readAsDataURL(blob);
      };

      recState = 'listening';
      mediaRecorder.start(400);
      maxDurationTimer = setTimeout(() => { if (mediaRecorder && mediaRecorder.state === 'recording') stopListening(); }, 35000);
      updateUi();
      if (pttAbortOnRelease) { pttAbortOnRelease = false; setTimeout(stopListening, 150); }
    } catch (e) {
      pttHolding = false;
      recState = 'idle';
      callMode = false;
      updateUi('יש לאשר גישה למיקרופון בדפדפן');
    }
  }

  function startListening() {
    if (recState !== 'idle' || isChatSendingBusy()) return;
    stopSpeaking();
    const useAi = sttMode === 'ai' || !SpeechRecognitionCls;
    if (useAi) startAudioFallbackStt();
    else startRealtimeStt();
  }

  function toggleListening() {
    if (recState === 'listening' || recState === 'starting') { stopListening(); return; }
    if (recState === 'transcribing' || isChatSendingBusy()) return;
    startListening();
  }

  function onMicPointerDown(ev) {
    if (ev && ev.pointerType === 'mouse' && ev.button !== 0) return;
    unlockTtsInGesture();
    if (recState === 'transcribing' || isChatSendingBusy()) return;
    pttDownHandled = true;
    if (recState === 'listening' || recState === 'starting') { stopListening(); return; }
    pttHolding = true;
    pttAbortOnRelease = false;
    pttPressAt = Date.now();
    const finishHold = () => {
      global.removeEventListener('pointerup', finishHold, true);
      global.removeEventListener('pointercancel', finishHold, true);
      const held = Date.now() - pttPressAt;
      pttHolding = false;
      if (held >= 320) {
        if (recState === 'listening') stopListening();
        else pttAbortOnRelease = true;
      } else {
        updateUi();
      }
    };
    global.addEventListener('pointerup', finishHold, true);
    global.addEventListener('pointercancel', finishHold, true);
    startListening();
  }

  function injectDrawerControls() {
    injectCssOnce();
    const drawer = document.getElementById('aiDrawer');
    if (!drawer || drawer.dataset.bavBound === '1') return;
    drawer.dataset.bavBound = '1';

    const toolbar = drawer.querySelector('.chat-toolbar');
    if (toolbar) {
      const strip = document.createElement('div');
      strip.className = 'bav-controls-strip';
      strip.innerHTML = `
        <div style="display:flex;gap:6px;flex-wrap:wrap;align-items:center;">
          <button type="button" class="bav-btn" id="bavCallModeBtn"></button>
          <button type="button" class="bav-btn" id="bavTtsToggleBtn"></button>
          <button type="button" class="bav-btn" id="bavSttModeBtn"></button>
        </div>
        <button type="button" class="bav-btn stop-spk" id="bavStopSpeakBtn" style="display:none;">⏹ עצור דיבור</button>
      `;
      toolbar.insertAdjacentElement('afterend', strip);

      strip.querySelector('#bavCallModeBtn').addEventListener('click', () => {
        unlockTtsInGesture();
        callMode = !callMode;
        if (callMode) {
          autoSpeak = true;
          localStorage.setItem(TTS_STORAGE_KEY, '1');
          updateUi();
          if (recState === 'idle' && !isSpeaking && !isChatSendingBusy()) startListening();
        } else {
          stopListening();
          stopSpeaking();
          updateUi();
        }
      });
      strip.querySelector('#bavTtsToggleBtn').addEventListener('click', () => {
        unlockTtsInGesture();
        autoSpeak = !autoSpeak;
        localStorage.setItem(TTS_STORAGE_KEY, autoSpeak ? '1' : '0');
        if (!autoSpeak) stopSpeaking();
        updateUi();
      });
      strip.querySelector('#bavSttModeBtn').addEventListener('click', () => {
        if (!SpeechRecognitionCls) {
          sttMode = 'ai';
          localStorage.setItem(STT_MODE_KEY, 'ai');
          updateUi('בדפדפן זה פעיל תמלול AI מדויק');
          return;
        }
        sttMode = sttMode === 'ai' ? 'live' : 'ai';
        localStorage.setItem(STT_MODE_KEY, sttMode);
        updateUi();
      });
      strip.querySelector('#bavStopSpeakBtn').addEventListener('click', () => {
        stopSpeaking();
      });
    }

    const inputBar = drawer.querySelector('.chat-input-bar');
    if (inputBar) {
      const statusBar = document.createElement('div');
      statusBar.id = 'bavStatusBar';
      statusBar.className = 'bav-status-bar';
      statusBar.innerHTML = `
        <span id="bavStatusTxt"></span>
        <button type="button" class="bav-btn" id="bavCancelStatusBtn" style="padding:2px 8px;font-size:11px;">עצור</button>
      `;
      inputBar.parentNode.insertBefore(statusBar, inputBar);
      statusBar.querySelector('#bavCancelStatusBtn').addEventListener('click', () => {
        callMode = false;
        stopListening();
        stopSpeaking();
        updateUi();
      });

      const micBtn = document.createElement('button');
      micBtn.type = 'button';
      micBtn.id = 'bavMicBtn';
      micBtn.className = 'bav-mic-btn';
      micBtn.innerHTML = `<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 2a3 3 0 0 0-3 3v7a3 3 0 0 0 6 0V5a3 3 0 0 0-3-3Z"/><path d="M19 10v2a7 7 0 0 1-14 0v-2"/><line x1="12" x2="12" y1="19" y2="22"/></svg>`;
      micBtn.addEventListener('pointerdown', onMicPointerDown);
      micBtn.addEventListener('click', () => {
        unlockTtsInGesture();
        if (pttDownHandled) { pttDownHandled = false; return; }
        toggleListening();
      });
      inputBar.insertBefore(micBtn, inputBar.firstChild);

      const sendBtn = document.getElementById('aiSendBtn');
      if (sendBtn) sendBtn.addEventListener('click', unlockTtsInGesture, true);
    }

    if ('speechSynthesis' in global && global.speechSynthesis.addEventListener) {
      global.speechSynthesis.addEventListener('voiceschanged', () => {}, { once: true });
    }

    updateUi();
  }

  function enhanceBotMessage(msgEl, rawText) {
    if (!msgEl) return;
    const actions = msgEl.querySelector('.msg-actions');
    if (!actions || actions.querySelector('[data-bav-speak]')) return;
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'msg-action-btn';
    btn.setAttribute('data-bav-speak', '1');
    btn.textContent = '🔊 השמע';
    btn.addEventListener('click', () => {
      unlockTtsInGesture();
      if (isSpeaking && btn.dataset.playing === '1') {
        btn.dataset.playing = '0';
        stopSpeaking();
      } else {
        document.querySelectorAll('[data-bav-speak]').forEach((b) => { b.dataset.playing = '0'; });
        btn.dataset.playing = '1';
        speakText(rawText, { autoListenAfter: false });
      }
    });
    actions.insertBefore(btn, actions.firstChild);
  }

  function onBotReply(rawText, msgEl) {
    enhanceBotMessage(msgEl, rawText);
    if (autoSpeak || callMode) {
      speakText(rawText, { autoListenAfter: callMode });
    } else {
      updateUi();
    }
  }

  function onBotError() {
    if (callMode && isChatSurfaceActive()) {
      if (autoSpeak) {
        speakText('סליחה, הקשר נקטע לרגע. אפשר ללחוץ שלח שוב או לדבר מחדש.', { autoListenAfter: false });
      } else {
        updateUi('הקשר נקטע — לחץ «שלח שוב» או על המיקרופון');
      }
    }
  }

  function stopAll() {
    callMode = false;
    stopListening();
    stopSpeaking();
    updateUi();
  }

  function init(config) {
    opts = { ...opts, ...(config || {}) };
    if (document.readyState === 'loading') {
      document.addEventListener('DOMContentLoaded', injectDrawerControls);
    } else {
      injectDrawerControls();
    }
  }

  global.BakaiAgentVoice = {
    init,
    onBotReply,
    onBotError,
    enhanceBotMessage,
    speakText,
    stopSpeaking,
    stopAll,
    prepareSpeechText,
    startVoiceCall() {
      injectDrawerControls();
      unlockTtsInGesture();
      callMode = true;
      autoSpeak = true;
      localStorage.setItem(TTS_STORAGE_KEY, '1');
      updateUi();
      startListening();
    },
  };
})(window);
