# Tonight's brief - 18/19 Dec 2026

Everything Matt asked for in the last 24 hours, in his words where it matters. Every change tonight is checked against this list.

## Ground rules (standing)
- **http://localhost:8765 is home and must not break or change look.** "I'll always want to go back to the http://localhost:8765 at this point, so ensure we don't fuck that up."
- The revamp is a **port of what he had**, not a new app: same tabs, same channels, same organisation (Digital tab included). "I simply wanted a port of what I had."
- Main focus: **tuning and hearing the right information on each frequency, and using SDRTrunk any time as needed.**
- Dongle stays behind the Dell dock; never change the Mac's sound output; scanner does not auto-run or auto-open.
- Claude commits and pushes every change to GitHub; Matt runs nothing.
- Works on phone, iPad and Mac at once; full desktop-style options on the phone.

## Look
- Started as "Minority Report / 24 / operations dashboard"; then "less Minority Report", "professional, like 24, CIA like"; now: **"make it look like the D-Tools dashboard or something"**, research what ham/SDR users do.
- Font: SF (Apple system) or anything more readable than the earlier condensed/mono fonts. "I hate the font you've got."
- Removed by request: the LIVE ticker ("bullshit, doesn't work"), the spinning radar sweep ("not accurate at all").
- Plain words: no "ENGINE"; label things as what they are (a radio station / channel).
- Header must not be a cloud of bubbles; organised and professional.

## Functional items raised tonight
- "Fix the scan. What is this 118 errors?" - USB error count now covers the last 10 min only; classic header says SCAN PAUSED - LISTENING (one dongle). Goes live on the next idle restart.
- Digital tab "lost all of its organisation" - the classic Digital tab is the reference (P25 sites with All 4 Sites, Metrolinx P25, one All Toronto NXDN row, trunked DMR, DMR groups, scan buttons).
- Listens cutting out after a few seconds - diagnosed as the dongle dropping off USB behind the dock (app-off test failed the same way). Offered: a clear "dongle disconnected" message with back-off.

## mattlock.ca/radio
- Publish "just like the Hartl dashboard" at www.mattlock.ca/radio. Done: its own Cloudflare Worker on mattlock.ca/radio*, invitation link, Hartl untouched.
- **Feed only while he is listening** ("I do not want to run my computer that hard"), plus **a button for a "2-hour scan"** that shares everything for 2 hours. Done in the feed; the button's same-origin route goes live on the next idle restart.
- No controls, no audio, no home location on the public page.

## Tonight's work order (00:40 -, at least 2-3 hours)
1. This brief.
2. Research: D-Tools Cloud visual language; SDR++, OpenWebRX, SDRTrunk, Rdio Scanner / trunk-recorder, RadioReference practice for Toronto P25 simulcast.
3. /ops = the classic app in a D-Tools-style layout (sidebar, clean cards, readable type). localhost:8765 unchanged.
4. Tuning audit: right mode and squelch per channel type; SDRTrunk from any tab and back.
5. mattlock.ca/radio in the same style; commit, push, short report.
