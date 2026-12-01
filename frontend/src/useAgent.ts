/**
 * The socket, the microphone, and the speaker — one hook.
 *
 * Three things here are load-bearing for the demo rather than incidental:
 *
 * **Barge-in.** Recognition runs continuously with interim results, so a
 * partial result arriving while the agent is talking is what "the user
 * interrupted" actually looks like. `speechSynthesis.cancel()` fires on the
 * first interim word, before the final transcript exists — waiting for the
 * final one would let the agent keep talking over the person correcting it.
 *
 * **Frames are binary.** The server sends JPEG bytes, not base64 in JSON. A
 * blob URL per frame, with the previous one revoked, because the live view is
 * the thing most likely to feel sluggish and base64 costs a third more bytes.
 *
 * **Recognition restarts itself.** Chrome ends a continuous session on its own
 * every so often; without the restart the microphone silently stops working
 * partway through a demo, which looks like the agent ignoring you.
 */
import { useCallback, useEffect, useRef, useState } from 'react';

export type Role = 'user' | 'agent' | 'system';

export interface Turn {
  id: number;
  role: Role;
  text: string;
  at: number;
  interim?: boolean;
}

export interface Action {
  id: number;
  tool: string;
  args?: Record<string, unknown>;
  ok?: boolean;
  summary?: string;
  running: boolean;
  at: number;
}

export interface WorkflowState {
  stage: string;
  fields: Record<string, string>;
  missing_required: string[];
  awaiting_confirmation: boolean;
  record_id: string | null;
  verified: boolean;
}

type Status = 'connecting' | 'live' | 'closed' | 'rejected';

interface SpeechRecognitionLike extends EventTarget {
  continuous: boolean;
  interimResults: boolean;
  lang: string;
  start: () => void;
  stop: () => void;
  abort: () => void;
  onresult: ((event: any) => void) | null;
  onend: (() => void) | null;
  onerror: ((event: any) => void) | null;
}

function recognitionCtor(): (new () => SpeechRecognitionLike) | null {
  const w = window as unknown as Record<string, unknown>;
  return (w.SpeechRecognition ?? w.webkitSpeechRecognition) as
    | (new () => SpeechRecognitionLike)
    | null;
}

export const SPEECH_SUPPORTED = recognitionCtor() !== null;

export function useAgent() {
  const [status, setStatus] = useState<Status>('connecting');
  const [notice, setNotice] = useState<string | null>(null);
  const [turns, setTurns] = useState<Turn[]>([]);
  const [actions, setActions] = useState<Action[]>([]);
  const [workflow, setWorkflow] = useState<WorkflowState | null>(null);
  const [frame, setFrame] = useState<string | null>(null);
  const [listening, setListening] = useState(false);
  const [speaking, setSpeaking] = useState(false);
  const [busy, setBusy] = useState(false);
  const [model, setModel] = useState<string | null>(null);
  const [provider, setProvider] = useState<string | null>(null);
  const [modelReady, setModelReady] = useState(true);
  const [secondsLeft, setSecondsLeft] = useState<number | null>(null);
  const [quota, setQuota] = useState<{
    remaining?: number | null;
    limit?: number | null;
    used?: number | null;
  } | null>(null);

  const ws = useRef<WebSocket | null>(null);
  const recog = useRef<SpeechRecognitionLike | null>(null);
  const wantListening = useRef(false);
  const lastFrameUrl = useRef<string | null>(null);
  const nextId = useRef(1);

  const push = useCallback((role: Role, text: string, interim = false) => {
    setTurns((prev) => {
      // Interim text replaces the previous interim line rather than stacking,
      // so the transcript reads like speech instead of a keystroke log.
      const base = prev.length && prev[prev.length - 1].interim ? prev.slice(0, -1) : prev;
      return [...base, { id: nextId.current++, role, text, at: Date.now(), interim }];
    });
  }, []);

  /* ---- speaking ---------------------------------------------------- */

  const speak = useCallback((text: string) => {
    if (!('speechSynthesis' in window) || !text.trim()) return;
    const utterance = new SpeechSynthesisUtterance(text);
    utterance.rate = 1.05;
    utterance.onstart = () => setSpeaking(true);
    utterance.onend = () => setSpeaking(false);
    utterance.onerror = () => setSpeaking(false);
    window.speechSynthesis.speak(utterance);
  }, []);

  const hush = useCallback(() => {
    if ('speechSynthesis' in window) window.speechSynthesis.cancel();
    setSpeaking(false);
  }, []);

  /* ---- the socket -------------------------------------------------- */

  useEffect(() => {
    const scheme = window.location.protocol === 'https:' ? 'wss' : 'ws';
    const url = `${scheme}://${window.location.host}/ws`;
    const socket = new WebSocket(url);
    socket.binaryType = 'blob';
    ws.current = socket;

    socket.onopen = () => setStatus('live');
    socket.onclose = () => {
      setStatus((s) => (s === 'rejected' ? s : 'closed'));
      setBusy(false);
    };
    socket.onerror = () => setNotice('The connection failed.');

    socket.onmessage = (event) => {
      if (event.data instanceof Blob) {
        const next = URL.createObjectURL(event.data);
        if (lastFrameUrl.current) URL.revokeObjectURL(lastFrameUrl.current);
        lastFrameUrl.current = next;
        setFrame(next);
        return;
      }
      let message: any;
      try {
        message = JSON.parse(event.data as string);
      } catch {
        return;
      }

      switch (message.type) {
        case 'ready':
          setModel(message.model ?? null);
          setProvider(message.provider ?? null);
          setModelReady(Boolean(message.model_configured));
          setSecondsLeft(message.seconds_left ?? null);
          setQuota(message.quota ?? null);
          if (!message.model_configured) {
            setNotice(
              'No language model is configured on the server, so the agent cannot think yet.',
            );
          } else if (message.quota?.remaining === 0) {
            // Said on arrival rather than discovered on the first sentence.
            // The free tier is 50 model requests a day and this is what being
            // out of them looks like — throttled, not broken.
            setNotice(
              "The free model allowance for today is used up, so the agent cannot think " +
                'right now. The CRM browser on the right is live and everything else works. ' +
                'The allowance resets at 00:00 UTC.',
            );
          }
          break;
        case 'rejected':
          setStatus('rejected');
          setNotice(message.text);
          break;
        case 'heard':
          push('user', message.text);
          setBusy(true);
          break;
        case 'say':
          push('agent', message.text);
          speak(message.text);
          break;
        case 'confirmed':
          push('system', `Confirmed: ${message.readback}`);
          break;
        case 'action_start':
          setActions((prev) => [
            ...prev,
            {
              id: nextId.current++,
              tool: message.tool,
              args: message.args,
              running: true,
              at: Date.now(),
            },
          ]);
          break;
        case 'action_end':
          setActions((prev) => {
            const index = [...prev]
              .reverse()
              .findIndex((a) => a.tool === message.tool && a.running);
            if (index === -1) {
              return [
                ...prev,
                {
                  id: nextId.current++,
                  tool: message.tool,
                  ok: message.ok,
                  summary: message.summary,
                  running: false,
                  at: Date.now(),
                },
              ];
            }
            const at = prev.length - 1 - index;
            const copy = [...prev];
            copy[at] = { ...copy[at], running: false, ok: message.ok, summary: message.summary };
            return copy;
          });
          break;
        case 'state':
          setWorkflow(message.workflow);
          break;
        case 'cancelled':
          push('system', `Stopped: ${message.reason}`);
          hush();
          setBusy(false);
          break;
        case 'interrupted':
          hush();
          setBusy(false);
          break;
        case 'turn_end':
          setBusy(false);
          break;
        case 'model_fallback':
          setModel(message.to);
          push('system', `${message.from} was rate-limited — switched to ${message.to}.`);
          break;
        case 'error':
          push('system', message.text);
          // A throttled free model is the likeliest thing a reviewer will hit,
          // and burying it in the transcript makes the agent look broken
          // rather than rate-limited.
          if (/rate-limit|allowance|quota/i.test(message.text ?? '')) {
            setNotice(message.text);
          }
          setBusy(false);
          break;
        case 'expired':
          setNotice(message.text);
          setBusy(false);
          break;
        case 'pong':
          setSecondsLeft(message.seconds_left ?? null);
          break;
      }
    };

    const heartbeat = window.setInterval(() => {
      if (socket.readyState === WebSocket.OPEN) {
        socket.send(JSON.stringify({ type: 'ping' }));
      }
    }, 15000);

    return () => {
      window.clearInterval(heartbeat);
      socket.close();
      if (lastFrameUrl.current) URL.revokeObjectURL(lastFrameUrl.current);
    };
  }, [push, speak, hush]);

  /* ---- sending ----------------------------------------------------- */

  const send = useCallback(
    (text: string) => {
      const socket = ws.current;
      if (!socket || socket.readyState !== WebSocket.OPEN || !text.trim()) return;
      hush(); // never talk over the person who just spoke
      socket.send(JSON.stringify({ type: 'utterance', text }));
    },
    [hush],
  );

  const interrupt = useCallback(() => {
    hush();
    const socket = ws.current;
    if (socket && socket.readyState === WebSocket.OPEN) {
      socket.send(JSON.stringify({ type: 'interrupt' }));
    }
    setBusy(false);
  }, [hush]);

  /* ---- listening --------------------------------------------------- */

  const startListening = useCallback(() => {
    const Ctor = recognitionCtor();
    if (!Ctor) {
      setNotice('This browser has no speech recognition. Use the text box — it does the same thing.');
      return;
    }
    wantListening.current = true;
    if (recog.current) return;

    const recognition = new Ctor();
    recognition.continuous = true;
    recognition.interimResults = true;
    recognition.lang = 'en-US';

    recognition.onresult = (event: any) => {
      let interim = '';
      for (let i = event.resultIndex; i < event.results.length; i += 1) {
        const result = event.results[i];
        const text = result[0].transcript as string;
        if (result.isFinal) {
          const finalText = text.trim();
          if (finalText) {
            push('user', finalText);
            send(finalText);
          }
        } else {
          interim += text;
          // Barge-in: stop talking on the first PARTIAL word. Waiting for the
          // final transcript means talking over the correction.
          if (window.speechSynthesis?.speaking) hush();
        }
      }
      if (interim.trim()) push('user', interim.trim(), true);
    };

    recognition.onerror = (event: any) => {
      if (event?.error === 'not-allowed' || event?.error === 'service-not-allowed') {
        wantListening.current = false;
        setListening(false);
        setNotice('Microphone access was blocked. Use the text box instead.');
      }
    };

    recognition.onend = () => {
      // Chrome ends a continuous session by itself; restart or the microphone
      // quietly dies mid-demo.
      if (wantListening.current) {
        try {
          recognition.start();
        } catch {
          /* already starting */
        }
      } else {
        setListening(false);
      }
    };

    recog.current = recognition;
    try {
      recognition.start();
      setListening(true);
    } catch {
      setNotice('Could not start the microphone.');
    }
  }, [push, send, hush]);

  const stopListening = useCallback(() => {
    wantListening.current = false;
    recog.current?.stop();
    recog.current = null;
    setListening(false);
  }, []);

  return {
    status,
    notice,
    turns,
    actions,
    workflow,
    frame,
    listening,
    speaking,
    busy,
    model,
    provider,
    modelReady,
    secondsLeft,
    quota,
    send,
    interrupt,
    startListening,
    stopListening,
    dismissNotice: () => setNotice(null),
  };
}
