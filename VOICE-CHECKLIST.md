# Manual voice check — 5 minutes

The one thing I could not verify: I cannot grant microphone permission or speak
into one. Everything else is covered by 45 automated tests and 7 against the
live CRM. **These nine checks are the remaining gap between "tested" and
"works".**

Open the demo URL in **Chrome, Edge or Safari**. Firefox has no speech
recognition — if you only have Firefox, use the text box and skip checks 1–3
and 7.

Tick as you go. If one fails, note the exact words you said and what it did.

---

### Does the microphone work at all

- [ ] **1.** Press **Start talking**. The browser asks for microphone
  permission → allow it. The button turns red and reads **● Listening**.

- [ ] **2.** Say: *"Hello, can you hear me?"*
  Your words appear in the transcript under **You** — greyed and italic while
  you speak, solid when you stop.

- [ ] **3.** The agent replies **out loud**, and the reply also appears under
  **Agent**.

### Does it do the job

- [ ] **4.** Say: *"Add a new contact called Priya."*
  → The browser panel navigates to Contacts and opens a blank form. The agent
  **asks for the surname** rather than inventing one.

- [ ] **5.** Say: *"Raman, and her email is priya.demo@example.invalid."*
  → You see the fields being typed in the real form, and the agent reads the
  details back and asks whether to save.

### The interruption, which is the point

- [ ] **6.** While the agent is **mid-sentence**, say *"Actually, make the
  surname Hartley."*
  → It **stops talking immediately** — that is the check — then changes the
  surname and reads the new details back.

- [ ] **7.** Start another sentence and press **Interrupt** halfway.
  → Speech stops at once and the transcript shows *Stopped*.

### Does it tell the truth

- [ ] **8.** Say: *"Yes, save it."*
  → It presses Save, then the **Workflow** panel goes to *Searching the CRM…*
  and finally **Verified in the CRM** with a record id. The note says the
  record was confirmed by searching, not taken from the save response.

- [ ] **9.** Say: *"Now add another contact called Sam Okafor."*
  → It refuses: one contact per session, because the CRM is a shared public
  demo.

---

## What "it didn't work" probably means

| What you see | Likely cause |
|---|---|
| **Start talking** is greyed out | Not Chrome/Edge/Safari. Use the text box |
| No permission prompt, nothing heard | Microphone blocked for the site. Check the padlock in the address bar |
| *"The free-model allowance for today is used up"* | Exactly that — it resets at 00:00 UTC. The CRM browser still works. The header chip shows how many requests are left |
| Transcript shows you, agent says nothing | Check your output volume; `speechSynthesis` uses the system voice |
| It hears a name wrongly | Browser recognition, not the agent. Correct it out loud — check 6 is the same mechanism |
| The browser panel is blank | The CRM demo is shared and sometimes slow. Reload |

## What I will do with the result

If checks 1–3 or 6–7 fail, that is a bug in `useAgent.ts` and I will fix it —
those are the paths I could only review, not run. Checks 4–5 and 8–9 are
already covered by automated tests against the real CRM, so a failure there is
more likely the shared demo being slow than a defect, but tell me either way.

**Until checks 1, 2, 3, 6 and 7 are ticked, I am not claiming full acceptance.**
