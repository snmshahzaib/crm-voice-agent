import { useEffect, useRef, useState } from 'react';
import { SPEECH_SUPPORTED, useAgent } from './useAgent';
import './App.css';

const STAGE_LABEL: Record<string, string> = {
  idle: 'Idle',
  contacts_open: 'Contacts open',
  form_open: 'Form open',
  collecting: 'Collecting details',
  awaiting_confirmation: 'Awaiting your confirmation',
  saving: 'Saving',
  duplicate_warning: 'The CRM says this may already exist',
  verifying: 'Verifying in the CRM',
  done: 'Verified in the CRM',
  failed: 'Failed',
};

/** Plain language, for a reviewer who has not read any of this code. */
const STAGE_HELP: Record<string, string> = {
  idle: 'Nothing started yet. Say what you want added.',
  contacts_open: 'The Contacts list is open in the browser on the left.',
  form_open: 'A blank contact form is open and ready to fill.',
  collecting: 'Filling in the form. Tell it anything that is missing or wrong.',
  awaiting_confirmation: 'It has read the details back and is waiting for you to say yes.',
  saving: 'Pressing Save in the CRM.',
  duplicate_warning: 'The CRM thinks this contact may already exist. Nothing has been saved.',
  verifying: 'Searching the CRM to check the contact is really there.',
  done: 'Found in the CRM. This is confirmed, not assumed.',
  failed: 'Something did not work. Nothing is being claimed as saved.',
};

const FIELD_LABEL: Record<string, string> = {
  firstName: 'First name',
  lastName: 'Last name',
  emailAddress: 'Email',
  phoneNumber: 'Phone',
  addressCity: 'City',
  addressState: 'State',
  addressCountry: 'Country',
  description: 'Description',
};

export default function App() {
  const agent = useAgent();
  const [draft, setDraft] = useState('');
  const transcriptEnd = useRef<HTMLDivElement>(null);
  const timelineEnd = useRef<HTMLDivElement>(null);

  useEffect(() => {
    transcriptEnd.current?.scrollIntoView({ behavior: 'smooth' });
  }, [agent.turns]);
  useEffect(() => {
    timelineEnd.current?.scrollIntoView({ behavior: 'smooth' });
  }, [agent.actions]);

  const stage = agent.workflow?.stage ?? 'idle';
  const verified = agent.workflow?.verified ?? false;
  const failed = stage === 'failed';
  const duplicate = stage === 'duplicate_warning';

  const submit = (event: React.FormEvent) => {
    event.preventDefault();
    const text = draft.trim();
    if (!text) return;
    agent.send(text);
    setDraft('');
  };

  return (
    <div className="shell">
      <header className="bar">
        <div className="brand">
          <span className="dot" data-status={agent.status} />
          <strong>CRM Voice Agent</strong>
          <span className="sub">EspoCRM · real browser automation</span>
        </div>
        <div className="bar-right">
          {agent.model && (
            <span className="chip mono">
              {agent.provider ? `${agent.provider} · ` : ''}
              {agent.model}
            </span>
          )}
          {agent.quota?.limit != null && (
            <span
              className="chip"
              data-tone={agent.quota.remaining === 0 ? 'warn' : undefined}
              title="OpenRouter free-tier model requests, resets 00:00 UTC"
            >
              {agent.quota.remaining ?? 0}/{agent.quota.limit} free requests
            </span>
          )}
          {agent.secondsLeft !== null && (
            <span className="chip">
              session {Math.floor(agent.secondsLeft / 60)}:
              {String(agent.secondsLeft % 60).padStart(2, '0')}
            </span>
          )}
          <span className="chip" data-tone={agent.status === 'live' ? 'ok' : 'warn'}>
            {agent.status}
          </span>
        </div>
      </header>

      {agent.notice && (
        <div className="notice" role="status">
          <span>{agent.notice}</span>
          <button onClick={agent.dismissNotice} aria-label="Dismiss">
            ×
          </button>
        </div>
      )}

      <main className="grid">
        {/* ---- conversation ---- */}
        <section className="panel conversation">
          <h2>Conversation</h2>

          <div className="transcript" aria-live="polite">
            {agent.turns.length === 0 && (
              <div className="onboarding">
                <p className="lede">
                  Press <strong>Start talking</strong> and say what you want. It drives the real
                  CRM on the right.
                </p>
                <ol>
                  <li>
                    <span className="num">1</span>
                    <div>
                      <strong>Just ask.</strong>
                      <em>“Add a contact called Priya Raman, email priya@example.invalid.”</em>
                      <span className="note">Leave out the surname and it will ask, not guess.</span>
                    </div>
                  </li>
                  <li>
                    <span className="num">2</span>
                    <div>
                      <strong>Change your mind.</strong>
                      <em>“Actually, make the surname Hartley.”</em>
                      <span className="note">Interrupt it mid-sentence — it stops and listens.</span>
                    </div>
                  </li>
                  <li>
                    <span className="num">3</span>
                    <div>
                      <strong>Say yes.</strong>
                      <em>“Yes, save it.”</em>
                      <span className="note">
                        It will not save until you do, then it checks the CRM before telling you it
                        worked.
                      </span>
                    </div>
                  </li>
                </ol>
                <p className="note">
                  No microphone? Type in the box below instead — it does the same thing.
                </p>
              </div>
            )}
            {agent.turns.map((turn) => (
              <div key={turn.id} className={`turn ${turn.role}`} data-interim={turn.interim}>
                <span className="who">
                  {turn.role === 'user' ? 'You' : turn.role === 'agent' ? 'Agent' : '—'}
                </span>
                <p>{turn.text}</p>
              </div>
            ))}
            <div ref={transcriptEnd} />
          </div>

          <div className="controls">
            <button
              className="mic"
              data-on={agent.listening}
              onClick={agent.listening ? agent.stopListening : agent.startListening}
              disabled={!SPEECH_SUPPORTED || agent.status !== 'live'}
              title={SPEECH_SUPPORTED ? '' : 'This browser has no speech recognition'}
            >
              {agent.listening ? '● Listening' : '🎤 Start talking'}
            </button>
            <button
              className="stop"
              onClick={agent.interrupt}
              disabled={!agent.busy && !agent.speaking}
            >
              Interrupt
            </button>
            {agent.speaking && <span className="speaking">speaking…</span>}
            {agent.busy && !agent.speaking && <span className="speaking">working…</span>}
          </div>

          {!SPEECH_SUPPORTED && (
            <p className="fallback-note">
              Speech recognition needs Chrome, Edge or Safari. The text box below does exactly the
              same thing.
            </p>
          )}

          <form className="composer" onSubmit={submit}>
            <input
              value={draft}
              onChange={(event) => setDraft(event.target.value)}
              placeholder="Or type instead of speaking…"
              aria-label="Message the agent"
              disabled={agent.status !== 'live'}
            />
            <button type="submit" disabled={agent.status !== 'live' || !draft.trim()}>
              Send
            </button>
          </form>
        </section>

        {/* ---- live browser ---- */}
        <section className="panel viewer">
          <h2>
            The actual browser
            <span className="sub">live frames from Playwright · Chromium</span>
          </h2>
          <div className="screen">
            {agent.frame ? (
              <img src={agent.frame} alt="Live view of the automated browser" />
            ) : (
              <div className="empty">Waiting for the first frame…</div>
            )}
          </div>
          <p className="hint">
            EspoCRM sends <code>X-Frame-Options: DENY</code>, so this cannot be an iframe. These
            are real screenshots of the browser the agent is driving.
          </p>
        </section>

        {/* ---- state ---- */}
        <section className="panel state">
          <h2>Workflow</h2>
          <div className={`stage stage-${stage}`}>
            {verified && <span className="tick">✓</span>}
            {failed && <span className="cross">✕</span>}
            {STAGE_LABEL[stage] ?? stage}
          </div>

          {verified && agent.workflow?.record_id && (
            <p className="verified-note">
              Confirmed by searching the Contacts list — record{' '}
              <code>{agent.workflow.record_id}</code>. Not taken from the save response.
            </p>
          )}
          {failed && (
            <p className="failed-note">
              The workflow did not complete. Nothing is being reported as saved.
            </p>
          )}
          {duplicate && (
            <p className="missing">
              EspoCRM's duplicate check is open. Nothing has been written — answer the agent to
              create it anyway or change the details.
            </p>
          )}

          <p className="stage-help">{STAGE_HELP[stage] ?? ''}</p>

          <h3>Contact</h3>
          {agent.workflow && Object.keys(agent.workflow.fields).length > 0 ? (
            <dl className="fields">
              {Object.entries(agent.workflow.fields).map(([key, value]) => (
                <div key={key}>
                  <dt>{FIELD_LABEL[key] ?? key}</dt>
                  <dd>{value}</dd>
                </div>
              ))}
            </dl>
          ) : (
            <p className="hint">Nothing collected yet.</p>
          )}

          {agent.workflow?.missing_required?.length ? (
            <p className="missing">
              Still needed: {agent.workflow.missing_required.map((f) => FIELD_LABEL[f] ?? f).join(', ')}
            </p>
          ) : null}

          <h3>Browser actions</h3>
          <ol className="timeline">
            {agent.actions.length === 0 && <li className="hint">No actions yet.</li>}
            {agent.actions.map((action) => (
              <li key={action.id} data-ok={action.ok} data-running={action.running}>
                <code>{action.tool}</code>
                {action.args && Object.keys(action.args).length > 0 && (
                  <span className="args">
                    {Object.entries(action.args)
                      .filter(([k]) => k !== 'confirmation_token')
                      .map(([k, v]) => `${k}=${String(v)}`)
                      .join(' ')}
                  </span>
                )}
                {action.running ? (
                  <span className="pending">running…</span>
                ) : (
                  <span className="summary">{action.summary}</span>
                )}
              </li>
            ))}
            <div ref={timelineEnd} />
          </ol>
        </section>
      </main>

      <footer className="foot">
        Creates one contact per session in the public EspoCRM demo, with synthetic data. Success is
        reported only after the record is found by searching the CRM.
      </footer>
    </div>
  );
}
