/**
 * Browser / WebView2 voice capability helper for Stage 15 Advanced Voice Assistant.
 *
 * Strictly honest:
 * - Clearly distinguishes browser Preview Web Speech API support from native Windows offline STT/TTS.
 * - Never fabricates unsupported audio engines or secretly records microphone audio.
 * - Enforces single active speech playback (no overlapping voices).
 * - Performs script-based Bengali/English detection and local wake-word phrase matching.
 */

export interface BrowserVoiceCapabilities {
  speechRecognitionSupported: boolean;
  speechSynthesisSupported: boolean;
  mediaDevicesSupported: boolean;
  isAndroid: boolean;
  isSecureContext: boolean;
}

export interface AvailableVoice {
  voiceURI: string;
  name: string;
  lang: string;
  localService: boolean;
}

export interface SpeechRecognitionEventLike {
  resultIndex: number;
  results: ArrayLike<{
    0: { transcript: string };
    isFinal: boolean;
  }>;
}

export interface SpeechRecognitionLike {
  lang: string;
  continuous: boolean;
  interimResults: boolean;
  onresult: ((event: SpeechRecognitionEventLike) => void) | null;
  onerror: ((event: { error?: string }) => void) | null;
  onend: (() => void) | null;
  start: () => void;
  stop: () => void;
  abort: () => void;
}

export function getBrowserVoiceCapabilities(): BrowserVoiceCapabilities {
  if (typeof window === 'undefined') {
    return {
      speechRecognitionSupported: false,
      speechSynthesisSupported: false,
      mediaDevicesSupported: false,
      isAndroid: false,
      isSecureContext: false,
    };
  }
  const win = window as unknown as {
    SpeechRecognition?: new () => SpeechRecognitionLike;
    webkitSpeechRecognition?: new () => SpeechRecognitionLike;
  };
  const ua = typeof navigator !== 'undefined' ? navigator.userAgent : '';
  return {
    speechRecognitionSupported: Boolean(win.SpeechRecognition ?? win.webkitSpeechRecognition),
    speechSynthesisSupported: typeof window.speechSynthesis !== 'undefined',
    mediaDevicesSupported:
      typeof navigator !== 'undefined' && Boolean(navigator.mediaDevices?.getUserMedia),
    isAndroid: /android/i.test(ua),
    isSecureContext: Boolean(window.isSecureContext),
  };
}

export function createSpeechRecognition(): SpeechRecognitionLike | null {
  if (typeof window === 'undefined') return null;
  const win = window as unknown as {
    SpeechRecognition?: new () => SpeechRecognitionLike;
    webkitSpeechRecognition?: new () => SpeechRecognitionLike;
  };
  const Ctor = win.SpeechRecognition ?? win.webkitSpeechRecognition;
  return Ctor ? new Ctor() : null;
}

export function listAvailableVoices(): AvailableVoice[] {
  if (typeof window === 'undefined' || !window.speechSynthesis) return [];
  const voices = window.speechSynthesis.getVoices();
  return voices
    .map((v) => ({
      voiceURI: v.voiceURI,
      name: v.name,
      lang: v.lang,
      localService: Boolean(v.localService),
    }))
    .sort((a, b) => {
      const aBnEn = /^(bn|en)/i.test(a.lang) ? 0 : 1;
      const bBnEn = /^(bn|en)/i.test(b.lang) ? 0 : 1;
      if (aBnEn !== bBnEn) return aBnEn - bBnEn;
      return a.name.localeCompare(b.name);
    });
}

const BENGALI_SCRIPT_RE = /[\u0980-\u09FF]/;

export function detectSpokenLanguage(text: string, preferred = 'auto'): string {
  const clean = (preferred || 'auto').trim();
  if (clean && clean !== 'auto') return clean;
  return BENGALI_SCRIPT_RE.test(text) ? 'bn-BD' : 'en-US';
}

export function matchesWakeWord(transcript: string, wakeWord: string): {
  matched: boolean;
  remainder: string;
} {
  const cleanPhrase = (wakeWord || 'hey sayron').trim().toLowerCase();
  if (!cleanPhrase) return { matched: false, remainder: transcript };
  const lower = (transcript || '').trim().toLowerCase();
  const idx = lower.indexOf(cleanPhrase);
  if (idx === -1) return { matched: false, remainder: transcript };
  const after = transcript.trim().slice(idx + cleanPhrase.length).replace(/^[,.\s]+/, '');
  return { matched: true, remainder: after };
}

export async function requestMicrophonePermission(): Promise<{
  granted: boolean;
  error?: string;
}> {
  if (typeof navigator === 'undefined' || !navigator.mediaDevices?.getUserMedia) {
    return {
      granted: false,
      error: 'Microphone access API is unavailable in this browser or context.',
    };
  }
  try {
    const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    // Release hardware tracks immediately after permission verification; never secretly record.
    stream.getTracks().forEach((track) => track.stop());
    return { granted: true };
  } catch (err) {
    const msg =
      err instanceof DOMException && err.name === 'NotAllowedError'
        ? 'Microphone permission was denied. Allow microphone access in your browser/OS settings.'
        : err instanceof DOMException && err.name === 'NotFoundError'
          ? 'No microphone device was detected on this device.'
          : err instanceof Error
            ? err.message
            : 'Could not access microphone.';
    return { granted: false, error: msg };
  }
}

export function pickVoiceForLanguage(
  lang: string,
  preferredVoiceUri?: string,
): SpeechSynthesisVoice | null {
  if (typeof window === 'undefined' || !window.speechSynthesis) return null;
  const voices = window.speechSynthesis.getVoices();
  if (voices.length === 0) return null;
  if (preferredVoiceUri) {
    const exact = voices.find((v) => v.voiceURI === preferredVoiceUri);
    if (exact) return exact;
  }
  const lowerLang = lang.toLowerCase();
  const prefix = lowerLang.split('-')[0];
  return (
    voices.find((v) => v.lang.toLowerCase() === lowerLang) ??
    voices.find((v) => v.lang.toLowerCase().startsWith(prefix)) ??
    null
  );
}

export function stopAllSpeech(): void {
  if (typeof window === 'undefined' || !window.speechSynthesis) return;
  try {
    window.speechSynthesis.cancel();
  } catch {
    // Ignore browser cleanup quirks.
  }
}

export function pauseSpeech(): void {
  if (typeof window === 'undefined' || !window.speechSynthesis) return;
  try {
    if (window.speechSynthesis.speaking && !window.speechSynthesis.paused) {
      window.speechSynthesis.pause();
    }
  } catch {
    // Ignore unsupported pause quirks on some mobile browsers.
  }
}

export function resumeSpeech(): void {
  if (typeof window === 'undefined' || !window.speechSynthesis) return;
  try {
    if (window.speechSynthesis.paused) {
      window.speechSynthesis.resume();
    }
  } catch {
    // Ignore unsupported resume quirks on some mobile browsers.
  }
}

export function speakText(
  text: string,
  opts: {
    language: string;
    voiceId?: string;
    speed?: number;
    volume?: number;
    onStart?: () => void;
    onEnd?: () => void;
    onError?: (message: string) => void;
  },
): boolean {
  if (typeof window === 'undefined' || !window.speechSynthesis) {
    opts.onError?.('Speech synthesis is unavailable in this browser.');
    return false;
  }
  const clean = text.trim();
  if (!clean) return false;

  // Hard non-overlap guarantee: cancel any prior utterance before speaking.
  stopAllSpeech();

  const resolvedLang = detectSpokenLanguage(clean, opts.language);
  const utterance = new SpeechSynthesisUtterance(clean);
  utterance.lang = resolvedLang;
  utterance.rate = Math.max(0.5, Math.min(opts.speed ?? 1.0, 2.0));
  utterance.volume = Math.max(0, Math.min(opts.volume ?? 1.0, 1.0));

  const voice = pickVoiceForLanguage(resolvedLang, opts.voiceId);
  if (voice) {
    utterance.voice = voice;
  }

  utterance.onstart = () => opts.onStart?.();
  utterance.onend = () => opts.onEnd?.();
  utterance.onerror = (evt) => {
    // Ignore intentional cancel interruptions.
    if (evt.error === 'interrupted' || evt.error === 'canceled') {
      opts.onEnd?.();
      return;
    }
    opts.onError?.(`Speech playback failed (${evt.error || 'unknown error'}).`);
  };

  try {
    window.speechSynthesis.speak(utterance);
    return true;
  } catch (err) {
    opts.onError?.(err instanceof Error ? err.message : 'Speech playback failed.');
    return false;
  }
}
