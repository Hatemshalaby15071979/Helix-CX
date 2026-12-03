/* Helix-CX frontend behaviour (P6.4/P6.8/P6.9).
   No secrets, tokens or tenant identifiers are stored in the browser.
   Voice WebSocket uses a short-lived single-use ticket issued over HTTPS. */

(function () {
  'use strict';

  // ---- Language preference (display only) ---------------------------------
  document.addEventListener('DOMContentLoaded', function () {
    document.querySelectorAll('[data-lang]').forEach(function (b) {
      b.addEventListener('click', function () { window.helixSetLanguage(b.dataset.lang); });
    });
    document.querySelectorAll('[data-voice-action]').forEach(function (b) {
      b.addEventListener('click', function () {
        const action = b.dataset.voiceAction;
        if (action === 'start') window.helixVoiceStart(document.getElementById('voice-session').value);
        else if (action === 'cancel') window.helixVoiceCancel();
        else if (action === 'stop') window.helixVoiceStop();
      });
    });
    const filter = document.querySelector('[data-conversation-filter]');
    if (filter && window.helixFilterConversations) {
      filter.addEventListener('input', function () { window.helixFilterConversations(filter.value); });
    }
  });

  function setLanguage(lang) {
    document.cookie = 'helix_lang=' + encodeURIComponent(lang) + '; path=/; max-age=31536000; samesite=Lax';
    window.location.reload();
  }
  window.helixSetLanguage = setLanguage;

  // ---- Event de-duplication and ordering ----------------------------------
  const seenEvents = new Set();
  window.helixSee = function (id) {
    if (!id) return true;
    if (seenEvents.has(id)) return false;
    seenEvents.add(id);
    if (seenEvents.size > 2000) seenEvents.clear();
    return true;
  };

  // ---- Voice workspace -----------------------------------------------------
  let ws = null;
  let currentGeneration = null;
  let mediaStream = null;
  let audioContext = null;
  let processor = null;
  let voiceActive = false;

  // Bounded reconnection state (P7): never loop unbounded, never reuse a
  // consumed ticket, never accept stale events from an older connection.
  let reconnectAttempts = 0;
  let reconnectTimer = null;
  let intentionallyClosed = false;
  let connectionGeneration = 0;
  const MAX_RECONNECT_ATTEMPTS = 5;
  const MAX_BACKOFF_MS = 8000;

  function voiceState(text, cls) {
    const el = document.getElementById('voice-state');
    if (!el) return;
    el.textContent = text;
    el.className = 'hx-voice-state ' + (cls || '');
  }

  function stopPlayback() {
    const audio = document.getElementById('voice-audio');
    if (!audio) return;
    audio.pause();
    audio.currentTime = 0;
    if (audio.src && audio.src.startsWith('blob:')) URL.revokeObjectURL(audio.src);
    audio.removeAttribute('src');
  }

  function sendControl(type) {
    if (ws && ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify({ type: type }));
  }
  function cleanupConnection() {
    intentionallyClosed = true;
    if (reconnectTimer) { clearTimeout(reconnectTimer); reconnectTimer = null; }
    stopMic();
    stopPlayback();
    if (ws) { try { ws.close(); } catch (_) {} ws = null; }
    connectionGeneration += 1; // invalidate events from the old connection
  }
  window.helixVoiceCancel = function () {
    sendControl('cancel');
    currentGeneration = null; // invalidate stale generation
    stopPlayback();
    voiceState('interrupted', 'error');
  };

  function downsample(buffer, targetRate) {
    const rate = audioContext.sampleRate;
    if (rate === targetRate) return buffer;
    const ratio = targetRate / rate;
    const length = Math.floor(buffer.length * ratio);
    const out = new Int16Array(length);
    for (let i = 0; i < length; i++) out[i] = buffer[Math.floor(i / ratio)];
    return out;
  }

  async function startMic() {
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) throw new Error('microphone unavailable');
    mediaStream = await navigator.mediaDevices.getUserMedia({ audio: true });
    audioContext = new (window.AudioContext || window.webkitAudioContext)();
    const source = audioContext.createMediaStreamSource(mediaStream);
    processor = audioContext.createScriptProcessor(4096, 1, 1);
    processor.onaudioprocess = function (e) {
      if (!voiceActive || !ws || ws.readyState !== WebSocket.OPEN) return;
      const pcm = downsample(e.inputBuffer.getChannelData(0), 16000);
      ws.send(pcm.buffer.slice(0));
    };
    source.connect(processor);
    processor.connect(audioContext.destination);
  }

  function stopMic() {
    voiceActive = false;
    if (processor) { processor.disconnect(); processor = null; }
    if (mediaStream) { mediaStream.getTracks().forEach(t => t.stop()); mediaStream = null; }
    if (audioContext) { audioContext.close(); audioContext = null; }
  }
  window.helixVoiceStop = function () {
    sendControl('end');
    cleanupConnection();
    voiceState('completed', '');
  };

  function scheduleReconnect(sessionId) {
    if (intentionallyClosed || reconnectAttempts >= MAX_RECONNECT_ATTEMPTS) {
      voiceState('connection failed', 'error');
      return;
    }
    reconnectAttempts += 1;
    const base = Math.min(MAX_BACKOFF_MS, 250 * Math.pow(2, reconnectAttempts - 1));
    const delay = base + Math.floor(Math.random() * base / 2); // jitter
    voiceState('reconnecting', '');
    reconnectTimer = setTimeout(function () {
      reconnectTimer = null;
      // Verify the session is still valid and obtain a FRESH ticket.
      fetch('/voice/sessions/' + encodeURIComponent(sessionId)).then(function (r) {
        if (!r.ok) throw new Error('session invalid');
        return r.json();
      }).then(function (session) {
        if (session.status === 'completed' || session.status === 'failed' || session.status === 'cancelled') {
          voiceState('session closed', 'error');
          return;
        }
        helixVoiceStart(sessionId, true);
      }).catch(function () { voiceState('session invalid', 'error'); });
    }, delay);
  }

  window.helixVoiceStart = async function (sessionId, isReconnect) {
    if (!isReconnect) {
      intentionallyClosed = false;
      reconnectAttempts = 0;
      connectionGeneration += 1;
    }
    const myGeneration = connectionGeneration;
    voiceState('connecting', '');
    try {
      const res = await fetch('/api/v1/voice/connection-ticket', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ voice_session_id: sessionId })
      });
      if (!res.ok) {
        voiceState('configuration required', 'error');
        return;
      }
      const data = await res.json();
      const scheme = location.protocol === 'https:' ? 'wss' : 'ws';
      ws = new WebSocket(scheme + '://' + location.host + '/api/v1/voice/sessions/' + sessionId + '/audio?ticket=' + encodeURIComponent(data.ticket));

      ws.onmessage = function (event) {
        if (myGeneration !== connectionGeneration) return; // stale connection
        if (typeof event.data === 'string') {
          let msg;
          try { msg = JSON.parse(event.data); } catch (_) { return; }
          if (msg.type === 'status') {
            voiceState(msg.status || msg.code || 'unknown', msg.status === 'responding' ? 'responding' : '');
          } else if (msg.type === 'partial') {
            const el = document.getElementById('voice-partial');
            if (el) el.textContent = msg.text || '';
          } else if (msg.type === 'final') {
            const el = document.getElementById('voice-final');
            if (el) el.textContent = msg.text || '';
            voiceState('processing', '');
          } else if (msg.type === 'text_fallback') {
            const el = document.getElementById('voice-final');
            if (el) el.textContent = msg.text || '';
            voiceState(msg.message || 'Audio unavailable; response shown as text.', 'error');
          } else if (msg.type === 'error') {
            voiceState(msg.code || 'error', 'error');
          }
        } else if (event.data instanceof Blob) {
          // Stale generations must never play.
          if (!currentGeneration) return;
          const audio = document.getElementById('voice-audio');
          if (!audio) return;
          const url = URL.createObjectURL(event.data);
          audio.src = url;
          audio.play().catch(function () {});
        }
      };

      ws.onopen = async function () {
        if (myGeneration !== connectionGeneration) return;
        reconnectAttempts = 0; // successful connection resets backoff
        try {
          if (!voiceActive) await startMic();
          voiceActive = true;
          voiceState('listening', 'listening');
        } catch (_) { voiceState('microphone permission denied', 'error'); }
      };
      ws.onclose = function () {
        if (myGeneration !== connectionGeneration) return;
        stopMic();
        if (!intentionallyClosed) scheduleReconnect(sessionId);
      };
      ws.onerror = function () { /* onclose handles reconnection */ };
    } catch (_) {
      if (!intentionallyClosed) scheduleReconnect(sessionId);
      else voiceState('connection failed', 'error');
    }
  };

  // Track the active generation via HTMX-driven attribute updates.
  document.body.addEventListener('htmx:afterSwap', function (e) {
    const el = document.getElementById('voice-generation');
    if (el && el.dataset.generation) currentGeneration = el.dataset.generation;
  });
})();
