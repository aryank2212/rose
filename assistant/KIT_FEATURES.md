# Rose 1.1: the feature kit beside CLOVE

Rose 1.1 is CLOVE (Rose 1.0) plus the feature kit: the 86 features picked for the first Rose (36 from rounds two to
four, 50 from the Iron Man set), in `assistant/rosekit/`, reached through `kit_find` / `kit_run` (`kit_host.py`).

Rose must keep working the same as CLOVE. So where both have a feature there is one owner:

- **CLOVE**: CLOVE's version is in charge and the kit's copy is hidden (`KIT_HIDDEN_TOOLS` in `kit_overlap.py`):
  `kit_find` doesn't list it, `kit_run` refuses it and names Rose's own tool. The kit may still use it internally
  (a mood still sets the volume).
- **kit**: new in Rose; CLOVE has nothing like it.
- **both**: CLOVE's part stays in charge and the kit adds the part CLOVE lacks, sometimes through a bridge in
  `kit_overlap.py` that adds lines to what CLOVE already says without changing it.

## 1. Kit skills

Feature ids: R = "New in 0.2" (rounds two to four), I = "New in 0.3: the Iron Man set" (section 2).

| Kit skill (rosekit/skills) | Features | CLOVE module that already covers it | Decision | Notes (hidden kit tools in `code`) |
|---|---|---|---|---|
| ambient | R33 | none | kit | |
| backup_guardian | I50 | backups.py (Rose's own memory backup, unpushed work) | both | kit checks the backups you set up ran; its daily check stays |
| basics | none | agenda.py, tools.py (reminder, set_reminder) | CLOVE | not loaded (kit_host SKIP_SKILLS) |
| battery_forecast | I41 | health.py (disk, memory only) | kit | |
| blueprint | I22 | none | kit | |
| body_breaks | I43 | focus.py | kit | bridged: Rose's focus sessions start and end its focus blocks |
| boot | I2 | none (Rose only greets after a brain switch) | kit | |
| brief | R30 (space fact line) | morning.py (morning briefing, own timer), screentime.py (nightly line), care.py (wind-down) | both | `daily_brief` hidden; the kit's morning/night timer is off; its lines join Rose's briefing (bridge) |
| calendar_voice | R20 | agenda.py (calendar tool, read-only iCal), calwatch.py | both | `calendar_day` hidden (Rose's calendar events reads); the kit adds add, move, cancel |
| captions | I38 | none | kit | |
| chess_coach | R31 | none | kit | |
| ci_announcer | I46 | work.py (GitHub digest in the morning briefing) | kit | |
| clap_wake | I37 | none | kit | needs Rose's microphone frames (gap, section 3) |
| clipboard_history | R9 | lifelog.py (clips: what he copied), tools.py clipboard | both | `clipboard_summarise` hidden; the kit adds putting an older copy back and pasting |
| codepair | R22 | tools.py debug, localdebug.py (run, diagnose, fix on Allow), pair_mode | CLOVE | `code_help`, `run_test_command`, `apply_fix` hidden |
| coding | none | delegate.py (delegate_to_agent, agents_status, job_status, cancel_job) | CLOVE | `hand_to_agent`, `agent_jobs`, `stop_agent` hidden |
| commit_writer | I47 | gitvoice.py / tools.py git (message, commit) | both | `write_commit_message`, `commit_with_draft` hidden; the kit adds release notes |
| daily_log | R11, R12 | daymem.py, routines (night_log), memory.py (conversation, recall) | both | `log_note` hidden (remember, day_update); the kit adds the nightly journal and "what did I do on Tuesday" |
| deck_forge | I27 | none | kit | |
| diagnostic | I10 | machines.py (machine_overview), health.py, doctor.py | both | the kit adds one worst-first readout of laptop, anton and network |
| dictation | none | dictate.py (dictate) | CLOVE | `start_dictation` hidden |
| docker_deck | I48 | machines.py (service: status, logs, start, stop, restart) | both | `docker_start`, `docker_stop`, `docker_logs_tail` hidden; the kit adds the deck table and restart-many |
| downloads | R16 | none | kit | |
| easter_eggs | I8 | none | kit | |
| email_triage | R21 | none (no Gmail in CLOVE) | kit | |
| emergency | I20 | none | kit | owner-only contact |
| expenses | R15 | expenses.py (spending from payment notifications) | both | `spending_summary` hidden; Rose's spending adds what was logged by voice or from a bank statement (bridge) |
| file_finder | I29 | tools.py search_files (by name), semantic_search.py | both | the kit adds finding by meaning |
| focus | R14 | focus.py (focus mode, Notch Work mode) | both | `start_focus`, `end_focus` hidden; Rose's sessions count toward the kit's streak (bridge) |
| gestures | R35 | none | kit | owner-only switch; status tool only |
| github_voice | R24 | git (local), pr_watcher.py | kit | issues and repo status |
| gsoc | R26 | none | kit | |
| guests | R6 | voicegate.py (voice_lock: only his voice) | kit | needs Rose's voice path (gap, section 3) |
| habits | R13 | habit_tracker.py (log_habit, habit_status, list_habits) | both | `habit_done` hidden; log_habit ticks off the kit's daily list and shows what's left (bridge) |
| health | R19 | health.py (disk, memory, own watch) | both | the kit adds heat, battery and power hogs, with its own warnings |
| homelab | none | machines.py, servers.py, anton_bridge.py | CLOVE | `homelab_status`, `restart_container`, `restart_tunnel` hidden; its watch is off when Rose watches anton (ANTON_HOST); photo backup stays |
| hud | I1, I5 | notch.py (Rose Notch) | kit | phone HUD is an owner-only switch |
| idea_board | I23 | none | kit | |
| intruder | I18 | none | kit | owner-only photo switch |
| knowledge_graph | I24 | none | kit | |
| launch_control | I31 | none | kit | its morning line joins Rose's briefing (bridge) |
| link_scanner | I16 | none | kit | |
| log_detective | I49 | machines.py (service logs), debug logs | both | the kit adds the explanation of the likely cause |
| macros | none | shortcut (voice shortcuts), macro_recorder.py | CLOVE | `start_teaching`, `done_teaching`, `run_routine`, `list_routines`, `delete_routine` hidden (its run_routine name clashes with Rose's Claude routines) |
| meeting | R28 | meeting_notes.py (meeting_summarize), calwatch.py | both | the kit adds recording the call (asks every time) |
| memory_search | R12 | memory.py (recall), chatsearch.py (search_chats), semantic_search.py | both | the kit adds a search over his notes folders |
| messages | none | notifications.py, autoreply.py, phone.py | CLOVE | not loaded (kit_host SKIP_SKILLS) |
| mission_clock | I4 | notch.py (timers) | kit | missions this week join Rose's briefing (bridge) |
| moods | R7 | base.set_mode (Work, DND, Sleep), smart_home.py scenes | kit | a mood is volume, brightness, music and apps |
| network_radar | I15 | none | kit | |
| news_radar | I33 | news.py (news tool, any topic) | both | `news_radar`, `news_more` hidden; its headlines on his topics join Rose's briefing (bridge) |
| orbits | I30 | none | kit | |
| papers | R27 | summarize (files and PDFs) | kit | arXiv papers at his level, then questions |
| personality | I7 | customize (style, persona) | kit | Rose's prompt doesn't read it yet (gap, section 3) |
| philosophy | R32 | none | kit | |
| phone | none | phone.py (Telegram inbox), text_me | CLOVE | no tools; its poller is off when it would read Rose's own bot |
| plugin_store | R36 | plugin_market.py (scaffold, its tools hidden in CLOVE) | kit | |
| power_bill | I42 | none | kit | |
| price_watch | I44 | research.py (watch a topic) | kit | |
| project | none | debug (run) | both | `run_tests` hidden; about_project stays |
| protocols | I9 | shortcut (voice shortcuts) | both | the kit adds the spoken countdown and "abort" |
| prototype_maker | I28 | none | kit | |
| read_aloud | R10 | study (read: a part at a time), summarize | CLOVE | `read_aloud`, `read_aloud_continue`, `read_aloud_stop` hidden |
| rewind | none | screentime.py (screen_time) | both | `screen_time` hidden; what_was_i_doing stays |
| run_numbers | I25 | none | kit | |
| satellites | I32 | none | kit | |
| scaffolder | I45 | none | kit | |
| scam_shield | I17 | none | kit | on demand; it sees no messages by itself (the kit's messaging is off) |
| screen | R8 | screen.py (look_at_screen, point_at, read_screen) | both | `look_at_screen` hidden; the kit adds "what's this" under the pointer |
| screen_ocr | I39 | read_screen | both | the kit adds offline OCR to the clipboard |
| self_upgrade | I13 | none | kit | checks the [upgrade] repo; installs only on Allow |
| selfcheck | none | doctor.py | CLOVE | not loaded (kit_host SKIP_SKILLS) |
| skill_forge | I12 | usertools.py (make_tool, use_tool: written, tested, approved) | CLOVE | `forge_skill`, `forge_list`, `forge_discard`, `install_forged_skill` hidden |
| sky | R29 | none | kit | |
| smart_home | I35 | smart_home.py (run_scene, list_scenes: shell scenes) | both | the kit adds Home Assistant devices |
| snapshots | R17 | none | kit | |
| sound_sense | I36 | none | kit | needs Rose's microphone frames (gap, section 3) |
| space | R30 | none | kit | the daily space fact joins Rose's briefing (bridge) |
| squad | I11 | delegate_to_agent (one job), jobs.py | kit | several jobs at once with progress |
| study | R25 | study.py (learning list, plan, block), coach.py (practice: cards, quizzes) | CLOVE | `study_start`, `study_next`, `study_quiz`, `study_answer`, `study_done`, `study_stop` hidden |
| suit_sounds | I6 | sounds.py (wake, done, sleep earcons) | both | the kit adds warning and error chimes; silent while muted, in DND, Sleep or quiet hours |
| system | R3 (undo) | tools.py (open_app, quit_app, window, volume, media, run_command), undo.py | CLOVE | `open_app`, `close_window`, `switch_to`, `volume`, `mute_sound`, `music`, `run_command`, `undo_last` hidden; brightness, lock_screen, list_windows, workspace, current_time stay; Rose's undo also undoes the kit's newer change (bridge) |
| terminal_helper | R23 | run_in_terminal, run_command | both | the kit adds suggesting and explaining a command before it runs |
| threat_board | I14 | anton_bridge.py (anton events) | kit | |
| translator_lens | I40 | translate, live_translate.py (scaffold) | both | the kit adds the on-screen lens; voice stays English |
| twin | R34 | autoreply.py, mystyle.py (reply_options, draft_message, pending_reply) | CLOVE | `twin_mode`, `twin_send`, `twin_skip` hidden |
| voice_charts | I26 | none | kit | |
| walkaway | I19 | presence_lock.py (presence_start, presence_stop) | CLOVE | `walkaway_on`, `walkaway_off`, `walkaway_status`, `walkaway_pick_phone` hidden |
| webcam | none | none | kit | owner-only switch |
| weekly_review | R18 | care.py (Sunday 20:00 weekly review, care action=weekly) | both | `weekly_review` hidden and its timer off; Rose's review adds screen time, focus, habits and loose ends (bridge) |
| welcome_back | I3 | away.py, briefing.py (catch_up, the away briefing) | CLOVE | `what_did_i_miss` hidden; its own welcome line is off |
| window_layouts | I34 | window (one window) | kit | |
| workbench | I21 | none | kit | |

## 2. The 86 features

| Id | Feature | Owner in Rose 1.1 | Status |
|---|---|---|---|
| R1 | Her face (orb on the notch) | CLOVE notch.py | CLOVE |
| R2 | Interrupt and correct | CLOVE turn_taking.py, brain_gemini.py (barge-in) | CLOVE; the 30 s "no, I meant" fix is the kit voice loop's (gap) |
| R3 | Undo | CLOVE undo.py + kit system.undo_last | both (bridge) |
| R4 | Far-field hearing | kit voice loop only | gap |
| R5 | Music ducking | kit voice loop only | gap |
| R6 | Guest mode | kit guests | gap (needs Rose's voice path) |
| R7 | Moods | kit moods | kit |
| R8 | Ask about this | kit screen.ask_about_this + CLOVE look_at_screen | both |
| R9 | Clipboard history | kit clipboard_history + CLOVE lifelog clips | both |
| R10 | Read aloud | CLOVE study (read), summarize | CLOVE |
| R11 | Daily log (nightly journal) | kit daily_log | both |
| R12 | Search notes and messages | CLOVE recall, search_chats, conversation + kit search_my_stuff, ask_my_log | both |
| R13 | Habits | CLOVE habit_tracker + kit habits | both (bridge) |
| R14 | Focus streaks | CLOVE focus + kit focus_streak | both (bridge) |
| R15 | Expenses | CLOVE spending + kit add_expense, import_statement | both (bridge) |
| R16 | Tidy downloads | kit downloads | kit |
| R17 | Project snapshots | kit snapshots | kit |
| R18 | Weekly review | CLOVE care weekly + kit lines | both (bridge) |
| R19 | Laptop health | CLOVE health + kit laptop_health | both |
| R20 | Calendar by voice | CLOVE calendar + kit calendar_add, calendar_move, calendar_cancel | both |
| R21 | Email triage | kit email | kit |
| R22 | Pair programming | CLOVE debug, pair_mode | CLOVE |
| R23 | Terminal helper | kit terminal_helper | both |
| R24 | GitHub by voice | kit github_voice | kit |
| R25 | Study planner | CLOVE study, practice | CLOVE |
| R26 | GSoC helper | kit gsoc | kit |
| R27 | Paper explainer | kit papers | kit |
| R28 | Meeting notes | kit meeting + CLOVE meeting_summarize | both |
| R29 | Sky tonight | kit sky | kit |
| R30 | Daily space fact | kit space (in Rose's briefing) | kit (bridge) |
| R31 | Chess coach | kit chess_coach | kit |
| R32 | Philosophy mode | kit philosophy | kit |
| R33 | Ambient display | kit ambient | kit |
| R34 | Message twin | CLOVE autoreply, reply_options, draft_message, pending_reply | CLOVE |
| R35 | Gestures | kit gestures | kit (owner-only) |
| R36 | Shared skills | kit plugin_store | kit |
| I1 | Holographic HUD | kit hud | kit |
| I2 | Boot sequence | kit boot | kit |
| I3 | Welcome back | CLOVE away.py, catch_up | CLOVE |
| I4 | Mission clock | kit mission_clock | kit (bridge: missions in the briefing) |
| I5 | Phone HUD | kit hud.phone_hud_link | kit (owner-only) |
| I6 | Suit sounds | kit suit_sounds + CLOVE sounds.py | both (quiet-gated) |
| I7 | Personality dial | kit personality | gap (Rose's prompt doesn't read it) |
| I8 | Easter eggs | kit easter_eggs | kit |
| I9 | Protocols | kit protocols + CLOVE shortcut | both |
| I10 | Full diagnostic | kit diagnostic | both |
| I11 | Agent squad | kit squad | kit |
| I12 | Skill forge | CLOVE make_tool | CLOVE |
| I13 | Self-upgrade | kit self_upgrade | kit |
| I14 | Threat board | kit threat_board | kit |
| I15 | Network radar | kit network_radar | kit |
| I16 | Link and file scanner | kit link_scanner | kit |
| I17 | Scam shield | kit scam_shield | kit (on demand) |
| I18 | Intruder alert | kit intruder | kit (owner-only) |
| I19 | Walk-away lock | CLOVE presence_lock (presence_start) | CLOVE |
| I20 | Emergency phrase | kit emergency | kit (owner-only) |
| I21 | Holo workbench | kit workbench | kit |
| I22 | Blueprint mode | kit blueprint | kit |
| I23 | Idea board | kit idea_board | kit |
| I24 | Knowledge graph | kit knowledge_graph | kit |
| I25 | Run the numbers | kit run_numbers | kit |
| I26 | Voice charts | kit voice_charts | kit |
| I27 | Deck forge | kit deck_forge | kit |
| I28 | Prototype maker | kit prototype_maker | kit |
| I29 | File finder | kit file_finder + CLOVE search_files | both |
| I30 | Orbit simulator | kit orbits | kit |
| I31 | Launch control | kit launch_control | kit (bridge: launch line in the briefing) |
| I32 | Satellites overhead | kit satellites | kit |
| I33 | News radar | CLOVE news + kit radar line | both (bridge) |
| I34 | Window choreography | kit window_layouts | kit |
| I35 | Smart home link | kit smart_home + CLOVE scenes | both |
| I36 | Sound sense | kit sound_sense | gap (needs Rose's microphone frames) |
| I37 | Clap wake | kit clap_wake | gap (needs Rose's microphone frames and wake) |
| I38 | Live captions | kit captions | kit |
| I39 | Screen OCR | kit screen_ocr | both |
| I40 | Translator lens | kit translator_lens | both |
| I41 | Battery forecast | kit battery_forecast | kit |
| I42 | Power bill | kit power_bill | kit |
| I43 | Body breaks | kit body_breaks | kit (bridge: Rose's focus) |
| I44 | Price watch | kit price_watch | kit |
| I45 | Project scaffolder | kit scaffolder | kit |
| I46 | CI announcer | kit ci_announcer | kit |
| I47 | Commit writer | CLOVE git + kit release notes | both |
| I48 | Docker deck | kit docker_deck + CLOVE service | both |
| I49 | Log detective | kit log_detective | both |
| I50 | Backup guardian | kit backup_guardian + CLOVE backups | both |

"Daily log and search" and "Study planner and GSoC helper" are one line each in the first Rose's README and two
features each here, which makes the 36.

## 3. Gaps (not covered by a loaded kit tool or by CLOVE inside Rose 1.1)

- **R4 far-field hearing, R5 music ducking, R2's "no, I meant" fix, R6 guest mode**: these live in the kit's own
  voice loop (`rosekit/voice/loop.py`), which Rose doesn't run; Rose hears through her own audio path (base.py).
  Guest mode's tool loads but nothing in Rose's audio path asks it. They need a bridge in Rose's audio path.
- **I36 sound sense, I37 clap wake**: they listen on `ctx.extras["audio_taps"]` and clap wake wakes
  `ctx.extras["voice_loop"]`; Rose doesn't feed microphone frames to the kit yet. Their tools load and say so.
- **I7 personality dial**: the kit keeps the style in `ctx.extras["personality_prompt"]`; Rose's prompt doesn't read
  it, so a change has no effect on how she talks. CLOVE's `customize` (style, persona) is what works today.

## 4. Background timers

| Kit timer | Rose's own | In Rose 1.1 |
|---|---|---|
| brief (morning 08:30, night wrap) | morning.py (morning briefing), screentime.py (22:30 line), care.py (wind-down) | kit's off; its lines join Rose's briefing |
| weekly_review (Sun 19:00) | care.py (Sun 20:00) | kit's off; its lines join Rose's review |
| homelab watch | servers.py (when ANTON_HOST is set) | kit's off when Rose watches anton |
| welcome_back line | away.py (away briefing) | kit's off |
| phone (Telegram poll) | phone.py | kit's off when it would read Rose's own bot |
| focus guard | focus.py | the kit's start_focus is hidden, so it never runs; Rose's sessions feed the kit's streak and body breaks |
| body breaks, price watch, CI announcer, launch alerts, sky, GSoC, health heat and battery, backup guardian, self-upgrade, mission clock, network radar, threat board | none | stay on |

Every kit notice goes through Rose: while she is muted, in Do Not Disturb or Sleep it waits in her held notes and
comes in her one summary when she's back (as her own notes do); during a focus session or quiet hours the
non-urgent ones (price, CI, news, sky, GSoC, upgrades) only show on Rose Notch, and the urgent kinds (breaks,
reminders, health, sounds, security, emergency) still speak. The kit's suit chimes are silent at those times too.
