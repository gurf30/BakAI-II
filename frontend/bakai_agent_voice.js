/**
 * BakAI-II Agent Two-Way Voice & Live Dictation Module
 * Enhances #aiDrawer in index.html, portal_advanced.html, and standalone chat.html:
 * - Instant live SpeechRecognition streaming directly into #aiQuestion as you speak (Desktop + Mobile)
 * - Clean separation between Live Dictation (streams text into input, stop or Send anytime)
 *   and hands-free Voice Call mode (auto-sends pause + TTS readback + re-listen)
 * - Deduplicated seamless Android/Desktop continuous restarts across short pauses
 * - Gemini AI audio transcription fallback ONLY when SpeechRecognition is unavailable/unsupported or selected
 */
(function (global) {
  'use strict';

  const SpeechRecognitionCls = global.SpeechRecognition || global.webkitSpeechRecognition || null;
  const TTS_STORAGE_KEY = 'bakai_agent_auto_tts';
  const STT_MODE_KEY = 'bakai_voice_stt_mode_v3'; // 'ai' (default) | 'live'
  const IS_MOBILE = /Android|iPhone|iPad|iPod/i.test(navigator.userAgent || '');
  const isTouchDevice = () => {
    try { if (global.matchMedia && global.matchMedia('(pointer: coarse)').matches) return true; } catch (_) {}
    return IS_MOBILE;
  };

  let opts = {
    getFarmId: () => localStorage.getItem('bakai_active_farm') || '0320013',
    getAuthHeaders: (extra) => extra || {},
    onSendQuestion: () => {},
  };

  let callMode = false;
  let autoSpeak = localStorage.getItem(TTS_STORAGE_KEY) === '1';
  let sttMode = localStorage.getItem(STT_MODE_KEY) || 'ai';
  let autoSendOnTranscribe = false;
  let recState = 'idle'; // 'idle' | 'starting' | 'listening' | 'transcribing'
  let isSpeaking = false;
  let activeSpeechStop = null;
  let activeFlushForSend = null;
  let mediaRecorder = null;
  let recChunks = [];
  let silenceTimer = null;
  let restartTimer = null;
  let pttHolding = false;
  let pttPressAt = 0;
  let pttIgnoreNextClick = false;
  let pttAbortOnRelease = false;
  let audioCtx = null;
  let speechQueueRunId = 0;
  let ttsUnlocked = false;
  let activeUtterance = null;
  let ttsWatchdogTimer = null;
  let ttsKeepAliveTimer = null;
  let livePreviewText = '';

  function getUiLangCode() {
    const raw = (typeof global.getBakaiLang === 'function')
      ? global.getBakaiLang()
      : (localStorage.getItem('bakai_lang') || localStorage.getItem('bakai_ui_lang') || 'he');
    const l = String(raw || 'he').toLowerCase();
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
        cursor: pointer; touch-action: manipulation; user-select: none;
      }
      .bav-mic-btn.listening { background: #dc2626; color: #fff; border-color: #dc2626; animation: bavPulse 1.1s infinite; }
      .bav-mic-btn.busy { background: #f59e0b; color: #fff; border-color: #f59e0b; }
      .bav-status-bar {
        padding: 7px 14px; background: #EFF4FA; border-top: 1px solid #D6DFEA;
        font-size: 12.5px; font-weight: 700; color: #1B365D;
        display: none; align-items: center; justify-content: space-between; gap: 8px;
      }
      .bav-status-bar.open { display: flex; }
      #bavStatusTxt { flex: 1; min-width: 0; overflow-wrap: anywhere; line-height: 1.35; }
      @keyframes bavPulse {
        0% { box-shadow: 0 0 0 0 rgba(220, 38, 38, 0.35); }
        70% { box-shadow: 0 0 0 8px rgba(220, 38, 38, 0); }
        100% { box-shadow: 0 0 0 0 rgba(220, 38, 38, 0); }
      }
      @media (max-width: 760px) {
        #aiDrawer:not(.bck-tools-open) .bav-controls-strip:not(.bav-force-open) { display: none !important; }
        .bav-controls-strip { padding: 5px 10px; gap: 5px; }
        .bav-btn { padding: 4px 9px; font-size: 11.5px; }
        .bav-mic-btn { width: 36px; height: 36px; }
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

  function joinInputParts(prefix, dictated) {
    const p = String(prefix || '');
    const d = String(dictated || '').trim();
    if (!d) return p;
    if (!p) return d;
    return /\s$/.test(p) ? (p + d) : (p + ' ' + d);
  }

  function mergeDictated(prevText, nextSeg) {
    const prev = String(prevText || '').trim();
    const next = String(nextSeg || '').trim();
    if (!next) return prev;
    if (!prev) return next;
    if (next === prev || prev.endsWith(next)) return prev;
    if (next.startsWith(prev)) return next;
    const prevWords = prev.split(/\s+/);
    const nextWords = next.split(/\s+/);
    const maxOverlap = Math.min(prevWords.length, nextWords.length, 6);
    for (let k = maxOverlap; k >= 1; k--) {
      if (prevWords.slice(-k).join(' ') === nextWords.slice(0, k).join(' ')) {
        return prevWords.concat(nextWords.slice(k)).join(' ');
      }
    }
    return prev + ' ' + next;
  }

  function setInputLiveValue(val) {
    const inp = document.getElementById('aiQuestion');
    if (!inp) return;
    inp.value = val;
    try {
      if (inp.tagName === 'TEXTAREA') {
        inp.style.height = 'auto';
        inp.style.height = Math.min(112, inp.scrollHeight || 42) + 'px';
        inp.scrollTop = inp.scrollHeight;
      } else {
        const isRtl = getComputedStyle(inp).direction === 'rtl';
        inp.scrollLeft = isRtl ? -inp.scrollWidth : inp.scrollWidth;
      }
      const len = inp.value.length;
      if (document.activeElement === inp && typeof inp.setSelectionRange === 'function') {
        inp.setSelectionRange(len, len);
      }
    } catch {}
  }

  function updateUi(customStatus) {
    global.__bakaiVoiceCallActive = callMode;
    const micBtn = document.getElementById('bavMicBtn');
    if (micBtn) {
      const activeRec = recState === 'listening' || recState === 'starting';
      micBtn.className = 'bav-mic-btn' + (activeRec ? ' listening' : recState === 'transcribing' ? ' busy' : '');
      micBtn.title = activeRec ? 'עצור הכתבה' : 'הכתבה חיה (דבר ויופיע טקסט מיד)';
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
      sttBtn.textContent = effectiveAi ? '🎙️ תמלול: AI' : '⚡ תמלול: חי';
      sttBtn.title = SpeechRecognitionCls
        ? 'מצב חי מזרים טקסט מיידית בזמן הדיבור; תמלול AI מקליט ושולח בסיום'
        : 'דפדפן זה משתמש בהקלטת AI בסיום הדיבור';
    }
    const stopSpkBtn = document.getElementById('bavStopSpeakBtn');
    if (stopSpkBtn) stopSpkBtn.style.display = isSpeaking ? 'inline-flex' : 'none';
    const stripEl = document.querySelector('#aiDrawer .bav-controls-strip');
    if (stripEl) stripEl.classList.toggle('bav-force-open', Boolean(callMode || isSpeaking));

    const quickSendBtn = document.getElementById('bavQuickSendBtn');
    if (quickSendBtn) {
      const isAiRec = (sttMode === 'ai' || !SpeechRecognitionCls) && recState === 'listening' && !callMode;
      const hasTxt = Boolean((livePreviewText || (document.getElementById('aiQuestion') && document.getElementById('aiQuestion').value) || '').trim());
      quickSendBtn.style.display = (isAiRec || (recState === 'listening' && !callMode && hasTxt)) ? 'inline-flex' : 'none';
      quickSendBtn.textContent = isAiRec ? '➤ שלח' : '📤 שלח עכשיו';
      quickSendBtn.title = isAiRec ? 'תמלל ושלח מיד ללא עצירה לבדיקה' : 'שלח כעת';
    }

    const cancelBtn = document.getElementById('bavCancelStatusBtn');
    if (cancelBtn) {
      const isAiRec = (sttMode === 'ai' || !SpeechRecognitionCls) && recState === 'listening' && !callMode;
      cancelBtn.textContent = isAiRec ? '⏹ עצור' : ((recState === 'listening' && !callMode) ? 'סיים' : 'עצור');
      cancelBtn.title = isAiRec ? 'הפסק הקלטה והצג תמלול לעריכה לפני שליחה' : 'עצור';
    }

    const bar = document.getElementById('bavStatusBar');
    const lbl = document.getElementById('bavStatusTxt');
    if (bar && lbl) {
      let msg = customStatus || '';
      if (!msg) {
        if (recState === 'starting') msg = '🎙️ פותח מיקרופון...';
        else if (recState === 'listening') {
          if (livePreviewText) {
            msg = `🎙️ ${livePreviewText}`;
          } else if (callMode) {
            msg = '🎙️ מקשיב... דבר כעת (יישלח אוטומטית בסיום)';
          } else if (sttMode === 'ai' || !SpeechRecognitionCls) {
            msg = pttHolding ? '🎙️ מקליט... שחרר בסיום הדיבור' : '🎙️ מקליט (AI)... לחץ סיים בסוף המשפט';
          } else {
            msg = '🎙️ מקשיב — דבר כעת והטקסט יופיע מיד...';
          }
        } else if (recState === 'transcribing') msg = '⏳ מתמלל הקלטה...';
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
      activeUtterance = u;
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
      u.onerror = () => advance();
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

  function clearRestartTimer() {
    if (restartTimer) { clearTimeout(restartTimer); restartTimer = null; }
  }

  function stopListening() {
    clearSilenceTimer();
    clearRestartTimer();
    pttHolding = false;
    pttAbortOnRelease = false;
    livePreviewText = '';
    if (activeSpeechStop) { activeSpeechStop(false); return true; }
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

  function flushDictationBeforeSend() {
    clearSilenceTimer();
    clearRestartTimer();
    pttHolding = false;
    pttAbortOnRelease = false;
    livePreviewText = '';
    if (activeFlushForSend) {
      activeFlushForSend();
      return;
    }
    if (activeSpeechStop) {
      activeSpeechStop(true);
    }
  }

  function submitTranscribedQuestion(text, forceSend = false) {
    const clean = String(text || '').trim();
    const inp = document.getElementById('aiQuestion');
    if (!clean || !inp) {
      if (callMode && isChatSurfaceActive()) {
        updateUi('לא זוהה דיבור ברור — נסה לדבר שוב');
      }
      return;
    }
    setInputLiveValue(clean);
    if (callMode || forceSend) {
      if (typeof opts.onSendQuestion === 'function') opts.onSendQuestion();
      updateUi();
    } else {
      inp.focus();
      updateUi();
    }
  }

  function startRealtimeStt() {
    const inp = document.getElementById('aiQuestion');
    const basePrefix = inp ? inp.value : '';
    let committedText = '';
    let currentFinal = '';
    let currentInterim = '';
    let activeRec = null;
    let userWantsListening = true;
    let stopped = false;
    let lastActivityAt = Date.now();
    let restartErrors = 0;

    livePreviewText = '';

    const getCombinedDictated = () => {
      const seg = [currentFinal, currentInterim].filter(Boolean).join(' ').trim();
      return mergeDictated(committedText, seg);
    };

    const refreshInputLive = () => {
      const dictated = getCombinedDictated();
      livePreviewText = dictated;
      setInputLiveValue(joinInputParts(basePrefix, dictated));
    };

    const detachHandlers = (r) => {
      if (!r) return;
      r.onstart = null;
      r.onresult = null;
      r.onerror = null;
      r.onend = null;
    };

    const finish = (skipFocus = false, statusOverride = '') => {
      if (stopped) return;
      stopped = true;
      userWantsListening = false;
      clearSilenceTimer();
      clearRestartTimer();
      activeSpeechStop = null;
      activeFlushForSend = null;
      const finalCombined = getCombinedDictated();
      if (activeRec) {
        detachHandlers(activeRec);
        try { activeRec.abort ? activeRec.abort() : activeRec.stop(); } catch {}
        activeRec = null;
      }
      recState = 'idle';
      livePreviewText = '';
      const fullVal = joinInputParts(basePrefix, finalCombined);
      setInputLiveValue(fullVal);
      if (callMode && !skipFocus) {
        updateUi();
        submitTranscribedQuestion(fullVal);
        return;
      }
      updateUi(statusOverride);
      if (!skipFocus && inp) inp.focus();
    };

    activeFlushForSend = () => finish(true);
    activeSpeechStop = (suppressFocus) => finish(!!suppressFocus);

    const launchPass = () => {
      if (stopped || !userWantsListening) return;
      let rec;
      try {
        rec = new SpeechRecognitionCls();
      } catch {
        stopped = true;
        userWantsListening = false;
        activeSpeechStop = null;
        activeFlushForSend = null;
        recState = 'idle';
        livePreviewText = '';
        startAudioFallbackStt();
        return;
      }
      activeRec = rec;
      currentFinal = '';
      currentInterim = '';
      rec.lang = getUiLangCode();
      rec.continuous = !IS_MOBILE;
      rec.interimResults = true;
      rec.maxAlternatives = 1;

      rec.onstart = () => {
        if (stopped || rec !== activeRec) return;
        recState = 'listening';
        updateUi();
      };

      rec.onresult = (ev) => {
        if (stopped || rec !== activeRec) return;
        recState = 'listening';
        restartErrors = 0;
        lastActivityAt = Date.now();
        let f = '';
        let inter = '';
        for (let i = 0; i < ev.results.length; i++) {
          const res = ev.results[i];
          const t = (res && res[0] && res[0].transcript) ? String(res[0].transcript).trim() : '';
          if (!t) continue;
          if (res.isFinal) f = f ? (f + ' ' + t) : t;
          else inter = inter ? (inter + ' ' + t) : t;
        }
        if (f || inter) {
          currentFinal = f;
          currentInterim = inter;
          refreshInputLive();
        }
        updateUi();

        clearSilenceTimer();
        if (callMode && !pttHolding && getCombinedDictated()) {
          silenceTimer = setTimeout(() => finish(false), 1500);
        } else if (!callMode) {
          silenceTimer = setTimeout(() => finish(false), 20000);
        }
      };

      rec.onerror = (ev) => {
        if (stopped || rec !== activeRec) return;
        const err = ev && ev.error ? String(ev.error) : '';
        if (err === 'not-allowed' || err === 'service-not-allowed') {
          callMode = false;
          finish(true, 'יש לאשר גישה למיקרופון בדפדפן');
          return;
        }
        if (err === 'audio-capture') {
          callMode = false;
          finish(true, 'לא נמצא מיקרופון פעיל במכשיר');
          return;
        }
        if (err === 'network' || err === 'language-not-supported') {
          if (!getCombinedDictated()) {
            detachHandlers(rec);
            try { rec.abort ? rec.abort() : rec.stop(); } catch {}
            stopped = true;
            userWantsListening = false;
            activeSpeechStop = null;
            activeFlushForSend = null;
            recState = 'idle';
            livePreviewText = '';
            updateUi('עובר לתמלול AI...');
            startAudioFallbackStt();
            return;
          }
          finish(false);
          return;
        }
        if (err === 'no-speech') {
          restartErrors++;
          if (callMode && !getCombinedDictated() && restartErrors >= 2) {
            finish(true, 'לא זוהה דיבור — לחץ על המיקרופון ודבר');
          }
          return;
        }
        if (err === 'aborted') {
          return;
        }
      };

      rec.onend = () => {
        if (stopped || rec !== activeRec) return;
        const seg = [currentFinal, currentInterim].filter(Boolean).join(' ').trim();
        if (seg) {
          committedText = mergeDictated(committedText, seg);
          currentFinal = '';
          currentInterim = '';
          refreshInputLive();
        }
        if (callMode) {
          if (committedText) {
            finish(false);
            return;
          }
          if (!userWantsListening || Date.now() - lastActivityAt > 12000 || restartErrors >= 3) {
            finish(true, 'לא זוהה דיבור — לחץ על המיקרופון ודבר');
            return;
          }
        } else {
          if (!userWantsListening || Date.now() - lastActivityAt > 20000 || restartErrors >= 4) {
            finish(false);
            return;
          }
        }
        clearRestartTimer();
        restartTimer = setTimeout(() => {
          if (!stopped && userWantsListening) launchPass();
        }, 60);
      };

      try {
        recState = 'starting';
        updateUi();
        rec.start();
        if (pttAbortOnRelease) {
          pttAbortOnRelease = false;
          setTimeout(() => finish(false), 120);
        } else if (!silenceTimer) {
          silenceTimer = setTimeout(() => {
            if (!getCombinedDictated()) finish(true, 'לא זוהה דיבור — נסה שוב');
            else finish(false);
          }, callMode ? 12000 : 20000);
        }
      } catch {
        if (!getCombinedDictated()) {
          stopped = true;
          userWantsListening = false;
          activeSpeechStop = null;
          activeFlushForSend = null;
          recState = 'idle';
          livePreviewText = '';
          startAudioFallbackStt();
        } else {
          finish(false);
        }
      }
    };

    launchPass();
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
    const inp = document.getElementById('aiQuestion');
    const basePrefix = inp ? inp.value : '';
    recState = 'starting';
    livePreviewText = '';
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
            if (rms > 0.015) { speechHeard = true; lastVoiceAt = Date.now(); }
            if (callMode && !pttHolding && Date.now() - startedAt > 1100) {
              const limit = speechHeard ? 1800 : 4000;
              if (Date.now() - lastVoiceAt >= limit) stopListening();
            }
          }, 120);
        }
      } catch {}

      mediaRecorder.ondataavailable = (e) => { if (e.data && e.data.size > 0) recChunks.push(e.data); };
      mediaRecorder.onstop = async () => {
        if (silenceMonitorId) clearInterval(silenceMonitorId);
        if (maxDurationTimer) clearTimeout(maxDurationTimer);
        if (audioCtx) { try { audioCtx.close(); } catch {} audioCtx = null; }
        stream.getTracks().forEach((t) => t.stop());
        const shouldAutoSend = autoSendOnTranscribe || callMode;
        autoSendOnTranscribe = false;
        const recMime = (mediaRecorder && mediaRecorder.mimeType) || mime || 'audio/webm';
        const blob = new Blob(recChunks, { type: recMime });
        if (blob.size < 500 || (!speechHeard && audioCtx === null && blob.size < 900)) {
          recState = 'idle';
          updateUi(callMode ? 'לא זוהה דיבור — לחץ על המיקרופון ודבר' : '');
          return;
        }
        recState = 'transcribing';
        updateUi(shouldAutoSend ? '⏳ מתמלל ושולח...' : '⏳ מתמלל הקלטה...');
        const reader = new FileReader();
        reader.onloadend = async () => {
          try {
            const farmId = opts.getFarmId();
            const effLang = (typeof global.getBakaiLang === 'function')
              ? global.getBakaiLang()
              : String(localStorage.getItem('bakai_lang') || localStorage.getItem('bakai_ui_lang') || localStorage.getItem('bakai_chat_lang') || 'he').toLowerCase();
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
                lang: effLang,
              }),
            });
            if (timer) clearTimeout(timer);
            const data = await res.json().catch(() => ({}));
            recState = 'idle';
            updateUi();
            if (res.ok && data.text) {
              submitTranscribedQuestion(joinInputParts(basePrefix, data.text), shouldAutoSend);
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
      mediaRecorder.start(300);
      maxDurationTimer = setTimeout(() => { if (mediaRecorder && mediaRecorder.state === 'recording') stopListening(); }, 60000);
      updateUi();
      if (pttAbortOnRelease) { pttAbortOnRelease = false; setTimeout(stopListening, 120); }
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
    if (recState === 'transcribing' || isChatSendingBusy()) return;
    if (recState !== 'idle') { pttIgnoreNextClick = false; return; }
    pttHolding = true;
    pttAbortOnRelease = false;
    pttIgnoreNextClick = true; // Prevent immediate trailing click from stopping right after pointerdown start
    pttPressAt = Date.now();
    const finishHold = (upEv) => {
      global.removeEventListener('pointerup', finishHold, true);
      global.removeEventListener('pointercancel', finishHold, true);
      const held = Date.now() - pttPressAt;
      pttHolding = false;
      if (upEv && upEv.type === 'pointercancel') {
        pttIgnoreNextClick = false;
        return;
      }
      if (held >= 450) {
        if (recState === 'listening') stopListening();
        else pttAbortOnRelease = true;
      }
      setTimeout(() => { pttIgnoreNextClick = false; }, 250);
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
        autoSpeak = !autoSpeak;
        localStorage.setItem(TTS_STORAGE_KEY, autoSpeak ? '1' : '0');
        if (autoSpeak) unlockTtsInGesture();
        else stopSpeaking();
        updateUi();
      });
      strip.querySelector('#bavSttModeBtn').addEventListener('click', () => {
        if (!SpeechRecognitionCls) {
          sttMode = 'ai';
          localStorage.setItem(STT_MODE_KEY, 'ai');
          updateUi('בדפדפן זה פעיל תמלול AI בסיום הדיבור');
          return;
        }
        sttMode = sttMode === 'ai' ? 'live' : 'ai';
        localStorage.setItem(STT_MODE_KEY, sttMode);
        if (recState !== 'idle') stopListening();
        updateUi(sttMode === 'live' ? '⚡ עבר לתמלול חי בזמן הדיבור' : '🎙️ עבר לתמלול AI בסיום הדיבור');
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
        <div style="display:flex;gap:5px;flex-shrink:0;align-items:center;">
          <button type="button" class="bav-btn active" id="bavQuickSendBtn" style="display:none;padding:2px 9px;font-size:11.5px;">📤 שלח עכשיו</button>
          <button type="button" class="bav-btn" id="bavCancelStatusBtn" style="padding:2px 9px;font-size:11.5px;">עצור</button>
        </div>
      `;
      inputBar.parentNode.insertBefore(statusBar, inputBar);
      statusBar.querySelector('#bavQuickSendBtn').addEventListener('click', () => {
        if ((sttMode === 'ai' || !SpeechRecognitionCls) && mediaRecorder && mediaRecorder.state === 'recording') {
          autoSendOnTranscribe = true;
          stopListening();
          return;
        }
        flushDictationBeforeSend();
        if (typeof opts.onSendQuestion === 'function') opts.onSendQuestion();
        updateUi();
      });
      statusBar.querySelector('#bavCancelStatusBtn').addEventListener('click', () => {
        if (recState === 'listening' && !callMode) {
          autoSendOnTranscribe = false;
          stopListening();
        } else {
          autoSendOnTranscribe = false;
          callMode = false;
          stopListening();
          stopSpeaking();
          updateUi();
        }
      });

      const micBtn = document.createElement('button');
      micBtn.type = 'button';
      micBtn.id = 'bavMicBtn';
      micBtn.className = 'bav-mic-btn';
      micBtn.innerHTML = `<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 2a3 3 0 0 0-3 3v7a3 3 0 0 0 6 0V5a3 3 0 0 0-3-3Z"/><path d="M19 10v2a7 7 0 0 1-14 0v-2"/><line x1="12" x2="12" y1="19" y2="22"/></svg>`;
      micBtn.addEventListener('pointerdown', onMicPointerDown);
      micBtn.addEventListener('click', () => {
        if (pttIgnoreNextClick) { pttIgnoreNextClick = false; return; }
        toggleListening();
      });
      inputBar.insertBefore(micBtn, inputBar.firstChild);

      const sendBtn = document.getElementById('aiSendBtn');
      if (sendBtn) {
        sendBtn.addEventListener('click', (ev) => {
          if (isChatSendingBusy()) return;
          if (recState === 'listening' && mediaRecorder && mediaRecorder.state === 'recording') {
            ev.preventDefault();
            ev.stopImmediatePropagation();
            autoSendOnTranscribe = true;
            stopListening();
            if (autoSpeak || callMode) unlockTtsInGesture();
            return;
          }
          flushDictationBeforeSend();
          if (autoSpeak || callMode) unlockTtsInGesture();
        }, true);
      }
      const qInp = document.getElementById('aiQuestion');
      if (qInp) {
        qInp.addEventListener('keydown', (e) => {
          if (e.key === 'Enter' && !e.shiftKey) {
            if (isTouchDevice()) return;
            if (recState === 'listening' && mediaRecorder && mediaRecorder.state === 'recording') {
              e.preventDefault();
              e.stopImmediatePropagation();
              autoSendOnTranscribe = true;
              stopListening();
              if (autoSpeak || callMode) unlockTtsInGesture();
              return;
            }
            flushDictationBeforeSend();
            if (autoSpeak || callMode) unlockTtsInGesture();
          }
        }, true);
      }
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
    const moreMenu = actions.querySelector('.bck-more-menu');
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = moreMenu ? 'bck-act-menu-item' : 'msg-action-btn';
    btn.setAttribute('data-bav-speak', '1');
    btn.textContent = '🔊 השמע';
    btn.addEventListener('click', () => {
      if (moreMenu) moreMenu.classList.remove('open');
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
    if (moreMenu) {
      moreMenu.insertBefore(btn, moreMenu.firstChild);
    } else {
      actions.insertBefore(btn, actions.firstChild);
    }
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
