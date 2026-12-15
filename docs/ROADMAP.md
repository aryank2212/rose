# ROSE roadmap

Everything planned for ROSE and Rose Notch, roughly in the order it is worth doing. Each line says what it is and
why. Move an item to "Done" with its commit when it ships.

## Planned

Nothing planned right now.

## Done

- The 39-item round (the six commits after 2110c66): reply hold, promises from his chats, drafts in his voice and
  client-ready replies (autoreply.py, promises.py); mood check-in, night wind-down, birthday eve, family check-ins,
  quiet friends, the weekly review with what ROSE learned (care.py); workouts and food, lost items, bills, trips,
  clipboard history (lifelog.py), screen time (screentime.py), commute mode; exams and revision plans, timetable,
  class notes, learning list, interview / viva / language practice, read aloud, focus music (study.py, focus.py);
  RedClove leads and money, GitHub digest, meeting action items, portfolio drafts, event radar (work.py); scam guard
  (scamguard.py), chat search (chatsearch.py), phone handoff (handoff.py), PC heat and battery (health.py), a voice
  lock that keeps learning (voicegate.py), voice notes written out (voicenotes.py) and every WhatsApp message he sends
  learned from (Rose Notch's WhatsApp link: `sent`). "What did I miss" was already there (catch_up).
- Rose Notch rebuilt and installed with the background-job and Anton live activities and the Analytics page. With
  little room on the home disk it builds with `CARGO_TARGET_DIR` on another drive; copy `rose-notch-hook` to
  `notch/target/release/` first, where the bundle config looks for it.
- Speaker-recognition model for the voice lock (WeSpeaker ResNet34, Kaldi-style features, checked beside the
  microphone thread); an older voiceprint keeps working until "learn my voice" moves it to the model — the commit after 0446a72
- Unmute by voice, morning briefing, screen help, git by voice, conversation by time, spoken summaries, call
  screening, place reminders, per-app focus rules, spending, practice coach, Hindi, Anton on the notch (needs the
  rebuild), backups, privacy dashboard and offline mode — 0446a72
- Voice lock (only his voice, music filtered), "mute yourself" — f46e316
- Health alerts, catch-up, undo, calendar focus and meeting prep, commitments, reply drafts, people notes, muted-app
  digest, fix-and-verify, review, Telegram hand-off — f46e316
- Voice shortcuts, predicted routines, adaptive learning, interaction settings, notification rules, live research,
  local debugging, analytics — 4132a2f
