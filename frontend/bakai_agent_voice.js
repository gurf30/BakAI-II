/**
 * BakAI-II Agent Two-Way Voice Conversation Module
 * Enhances #aiDrawer in both main portal (index.html) and portal_advanced.html:
 * - Microphone input (Web Speech API live streaming + Gemini audio transcription fallback)
 * - Auto-stop on silence OR Hold-to-Talk (PTT)
 * - Natural TTS readout per message & auto-read mode (handles Android/Chrome long-text chunking)
 * - Hands-free "Voice Call" loop: listen -> auto-send -> speak answer -> listen again
 */
(function (global) {
  'use strict';

  const SpeechRecognitionCls = global.SpeechRecognition || global.webkitSpeechRecognition || null;
  const TTS_STORAGE_KEY = 'bakai_agent_auto_tts';

  let opts = {
    getFarmId: () => localStorage.getItem('bakai_active_farm') || '0320013',
    getAuthHeaders: (extra) => extra || {},
    onSendQuestion: () => {},
  };

  let callMode = false;
  let autoSpeak = localStorage.getItem(TTS_STORAGE_KEY) === '1';
  let recState = 'idle'; // 'idle' | 'listening' | 'transcribing'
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

  function getUiLangCode() {
    const l = (localStorage.getItem('bakai_ui_lang') || 'he').toLowerCase();
    return { he: 'he-IL', en: 'en-US', th: 'th-TH', ml: 'ml-IN' }[l] || 'he-IL';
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
        padding: 5px 16px; background: #EFF4FA; border-top: 1px solid #D6DFEA;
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
    // Keep only readable label from markdown links (omit raw /api/... paths)
    s = s.replace(/\[([^\]]+)\]\([^)]+\)/g, '$1');
    // Replace markdown tables cleanly with brief notice + keep prose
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

  function splitSpeechChunks(text, maxLen = 210) {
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
    const micBtn = document.getElementById('bavMicBtn');
    if (micBtn) {
      micBtn.className = 'bav-mic-btn' + (recState === 'listening' ? ' listening' : recState === 'transcribing' ? ' busy' : '');
      micBtn.title = recState === 'listening' ? 'עצור הקלטה ושלח' : 'דבר עם סוכן בקאי (לחיצה קצרה או החזקה רצופה)';
    }
    const callBtn = document.getElementById('bavCallModeBtn');
    if (callBtn) {
      callBtn.className = 'bav-btn' + (callMode ? ' call-active' : '');
      callBtn.textContent = callMode ? '📞 שיחה קולית פעילה (לחץ לסיום)' : '📞 התחל שיחה קולית';
    }
    const ttsBtn = document.getElementById('bavTtsToggleBtn');
    if (ttsBtn) {
      ttsBtn.className = 'bav-btn' + (autoSpeak ? ' active' : '');
      ttsBtn.textContent = autoSpeak ? '🔊 הקראה קולית: פעיל' : '🔇 הקראה קולית: כבוי';
    }
    const stopSpkBtn = document.getElementById('bavStopSpeakBtn');
    if (stopSpkBtn) stopSpkBtn.style.display = isSpeaking ? 'inline-flex' : 'none';

    const bar = document.getElementById('bavStatusBar');
    const lbl = document.getElementById('bavStatusTxt');
    if (bar && lbl) {
      let msg = customStatus || '';
      if (!msg) {
        if (recState === 'listening') msg = pttHolding ? '🎙️ מקליט... שחרר בסיום הדיבור לשליחה' : '🎙️ מקשיב... דבר כעת (יישלח אוטומטית בסיום)';
        else if (recState === 'transcribing') msg = '⏳ מתמלל דיבור ושולח לבקאי...';
        else if (isSpeaking) msg = '🔊 בקאי משיב בקול...';
        else if (callMode) msg = '📞 שיחה קולית פתוחה — לחץ על המיקרופון או המתן';
      }
      lbl.textContent = msg;
      bar.classList.toggle('open', !!msg);
    }
  }

  function stopSpeaking() {
    speechQueueRunId++;
    isSpeaking = false;
    try { if ('speechSynthesis' in global) global.speechSynthesis.cancel(); } catch {}
    updateUi();
  }

  function speakText(rawMd, { autoListenAfter = false } = {}) {
    if (!('speechSynthesis' in global)) {
      if (autoListenAfter && callMode) setTimeout(() => startListening(), 250);
      return;
    }
    const clean = prepareSpeechText(rawMd);
    if (!clean) {
      if (autoListenAfter && callMode) setTimeout(() => startListening(), 250);
      return;
    }
    stopSpeaking();
    const runId = speechQueueRunId;
    const chunks = splitSpeechChunks(clean, 200);
    if (!chunks.length) return;
    isSpeaking = true;
    updateUi();

    let idx = 0;
    const lang = getUiLangCode();
    const speakNext = () => {
      if (runId !== speechQueueRunId) return;
      if (idx >= chunks.length) {
        isSpeaking = false;
        updateUi();
        if (autoListenAfter && callMode && document.getElementById('aiDrawer')?.classList.contains('open')) {
          setTimeout(() => { if (callMode && recState === 'idle') startListening(); }, 350);
        }
        return;
      }
      const u = new SpeechSynthesisUtterance(chunks[idx++]);
      u.lang = lang;
      u.rate = 1.03;
      u.onend = speakNext;
      u.onerror = () => {
        if (runId === speechQueueRunId) { isSpeaking = false; updateUi(); }
      };
      try {
        global.speechSynthesis.speak(u);
      } catch {
        isSpeaking = false;
        updateUi();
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
    return false;
  }

  function submitTranscribedQuestion(text) {
    const clean = String(text || '').trim();
    const inp = document.getElementById('aiQuestion');
    if (!clean || !inp) {
      if (callMode && document.getElementById('aiDrawer')?.classList.contains('open')) {
        updateUi('לא זוהה דיבור — נסה לדבר שוב');
      }
      return;
    }
    inp.value = clean;
    if (typeof opts.onSendQuestion === 'function') opts.onSendQuestion();
  }

  function startRealtimeStt() {
    let finalTxt = '';
    let latestInterim = '';
    let stopped = false;
    const rec = new SpeechRecognitionCls();
    rec.lang = getUiLangCode();
    rec.continuous = true;
    rec.interimResults = true;

    const finish = () => {
      if (stopped) return;
      stopped = true;
      clearSilenceTimer();
      activeSpeechStop = null;
      try { rec.stop(); } catch {}
      recState = 'idle';
      const combined = (finalTxt || latestInterim || '').trim();
      updateUi();
      submitTranscribedQuestion(combined);
    };

    activeSpeechStop = finish;
    rec.onresult = (ev) => {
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
      if (inp && preview) inp.value = preview;
      clearSilenceTimer();
      if (!pttHolding) {
        silenceTimer = setTimeout(finish, 1800);
      }
    };
    rec.onerror = (ev) => {
      if (stopped) return;
      if (ev.error === 'not-allowed' || ev.error === 'service-not-allowed') {
        stopped = true;
        activeSpeechStop = null;
        recState = 'idle';
        callMode = false;
        updateUi('יש לאשר גישה למיקרופון בדפדפן');
        return;
      }
      // Fallback transparently to server Gemini transcription if Web Speech fails
      if (!finalTxt && !latestInterim) {
        stopped = true;
        activeSpeechStop = null;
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
      startAudioFallbackStt();
    }
  }

  async function startAudioFallbackStt() {
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      recState = 'idle';
      updateUi('הדפדפן אינו תומך בהקלטת מיקרופון');
      return;
    }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      const mime = MediaRecorder.isTypeSupported('audio/webm') ? 'audio/webm' : 'audio/mp4';
      mediaRecorder = new MediaRecorder(stream, { mimeType: mime });
      recChunks = [];
      let speechHeard = false;
      let lastVoiceAt = Date.now();
      let silenceMonitorId = null;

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
            if (rms > 0.025) { speechHeard = true; lastVoiceAt = Date.now(); }
            if (!pttHolding && Date.now() - startedAt > 1800) {
              const limit = speechHeard ? 1700 : 5000;
              if (Date.now() - lastVoiceAt >= limit) stopListening();
            }
          }, 150);
        }
      } catch {}

      mediaRecorder.ondataavailable = (e) => { if (e.data && e.data.size > 0) recChunks.push(e.data); };
      mediaRecorder.onstop = async () => {
        if (silenceMonitorId) clearInterval(silenceMonitorId);
        if (audioCtx) { try { audioCtx.close(); } catch {} audioCtx = null; }
        stream.getTracks().forEach((t) => t.stop());
        const blob = new Blob(recChunks, { type: mediaRecorder.mimeType || mime });
        if (blob.size < 450) {
          recState = 'idle';
          updateUi();
          return;
        }
        recState = 'transcribing';
        updateUi();
        const reader = new FileReader();
        reader.onloadend = async () => {
          try {
            const farmId = opts.getFarmId();
            const res = await fetch(`/api/farms/${encodeURIComponent(farmId)}/chat/transcribe`, {
              method: 'POST',
              credentials: 'same-origin',
              headers: opts.getAuthHeaders({ 'Content-Type': 'application/json' }),
              body: JSON.stringify({
                audio_base64: reader.result,
                mime_type: blob.type || mime,
                lang: (localStorage.getItem('bakai_ui_lang') || 'he').toLowerCase(),
              }),
            });
            const data = await res.json().catch(() => ({}));
            recState = 'idle';
            updateUi();
            if (res.ok && data.text) submitTranscribedQuestion(data.text);
            else if (!res.ok) updateUi(data.detail || 'שגיאה בתמלול');
          } catch (e) {
            recState = 'idle';
            updateUi('שגיאת רשת בתמלול: ' + (e.message || ''));
          }
        };
        reader.readAsDataURL(blob);
      };

      recState = 'listening';
      mediaRecorder.start(400);
      updateUi();
      if (pttAbortOnRelease) { pttAbortOnRelease = false; setTimeout(stopListening, 150); }
    } catch (e) {
      pttHolding = false;
      recState = 'idle';
      callMode = false;
      updateUi('מיקרופון חסום: ' + (e.message || ''));
    }
  }

  function startListening() {
    if (recState !== 'idle') return;
    stopSpeaking();
    if (SpeechRecognitionCls) startRealtimeStt();
    else startAudioFallbackStt();
  }

  function toggleListening() {
    if (recState === 'listening') { stopListening(); return; }
    if (recState === 'transcribing') return;
    startListening();
  }

  function onMicPointerDown(ev) {
    if (ev && ev.pointerType === 'mouse' && ev.button !== 0) return;
    if (recState === 'transcribing') return;
    pttDownHandled = true;
    if (recState === 'listening') { stopListening(); return; }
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
        </div>
        <button type="button" class="bav-btn stop-spk" id="bavStopSpeakBtn" style="display:none;">⏹ עצור דיבור</button>
      `;
      toolbar.insertAdjacentElement('afterend', strip);

      strip.querySelector('#bavCallModeBtn').addEventListener('click', () => {
        callMode = !callMode;
        if (callMode) {
          autoSpeak = true;
          localStorage.setItem(TTS_STORAGE_KEY, '1');
          updateUi();
          if (recState === 'idle' && !isSpeaking) startListening();
        } else {
          stopListening();
          stopSpeaking();
          updateUi();
        }
      });
      strip.querySelector('#bavTtsToggleBtn').addEventListener('click', () => {
        autoSpeak = !autoSpeak;
        localStorage.setItem(TTS_STORAGE_KEY, autoSpeak ? '1' : '0');
        if (!autoSpeak) stopSpeaking();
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
        if (pttDownHandled) { pttDownHandled = false; return; }
        toggleListening();
      });
      inputBar.insertBefore(micBtn, inputBar.firstChild);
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
    enhanceBotMessage,
    speakText,
    stopSpeaking,
    stopAll,
    prepareSpeechText,
    startVoiceCall() {
      injectDrawerControls();
      callMode = true;
      autoSpeak = true;
      localStorage.setItem(TTS_STORAGE_KEY, '1');
      updateUi();
      startListening();
    },
  };
})(window);
