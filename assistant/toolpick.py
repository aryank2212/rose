"""Offer the model only the tools a request can need.

Sending all ~110 tool definitions on every turn costs thousands of tokens, slows the reply and makes wrong picks
more likely. A request gets the CORE tools plus the groups its words point at, plus whatever it used in the last
few turns (so "and restart it" still has `service`). Pure keyword matching: instant and free.
"""
import re

CORE = {"news", "run_command", "open_url", "web_search", "open_app", "look_at_screen", "set_reminder", "remember", "recall",
        "todo", "show_plan", "update_step", "record_approval", "ask_gemini", "job_status", "cancel_job",
        "switch_brain", "recall_research", "answer_agent", "kit_find", "kit_run"}

GROUPS = [
    (r"\b(chrome|tab|tabs|page|site|website|click|scroll|type|fill|form|whatsapp|gmail|email|mail|linkedin|github|"
     r"youtube|instagram|insta|inbox|dm|dms|discord|telegram|twitter|login|log in|sign in|bookmark|reply|message|chat|send)\b",
     {"browser", "open_bookmark", "find_bookmarks", "delegate_to_claude"}),
    (r"\b(file|files|folder|directory|dir|note|notes|script|config|open .*\.(?:py|md|txt|json|pdf)|read|write|save|"
     r"document|pdf|summari[sz]e)\b",
     {"search_files", "open_path", "read_file", "write_file", "list_dir", "summarize_document"}),
    (r"\b(volume|louder|quieter|mute|music|song|play|pause|resume|next|previous|skip|spotify|youtube|video)\b",
     {"volume", "media", "play_spotify", "play_youtube"}),
    (r"\b(anton|server|homelab|machine|docker|container|service|restart|logs?|disk|memory|ram|cpu|uptime|systemd|"
     r"jellyfin|gitea|immich|ssh|health|status|running|down|crash(?:ed|ing)?)\b",
     {"machine_overview", "service", "anton_status", "anton_tools", "anton_run", "anton_events", "talk_to_anton"}),
    (r"\b(code|coding|bug|fix|build|project|repo|repository|refactor|test|tests|function|app|feature|commit|push|"
     r"pull request|pr|merge|branch|git|kilo|opencode|claude|codex|agent)\b",
     {"delegate_to_claude", "delegate_to_opencode", "delegate_to_agent", "agents_status", "git_status",
      "git_commit_push", "open_pr", "code_review", "pr_status", "pr_merge"}),
    (r"\b(call|phone|ring|meet|google meet|dial|hang up|answer)\b",
     {"call", "call_me", "call_me_free", "hangup_call", "mobile_call_status", "mobile_call_answer",
      "mobile_call_hangup", "mobile_call_list"}),
    (r"\b(morning|night|weekly|routine|plan for today|my day|log my day|what'?s left|finished|done with|review)\b",
     {"run_routine", "routine_reply", "day_status", "day_update", "morning_briefing"}),
    (r"\b(research|find out|look into|compare|in depth|everything about|investigate)\b",
     {"deep_research"}),
    (r"\b(where|point|show me|screen|error|button|icon|highlight|watch)\b",
     {"point_at", "clear_pointer", "debug_screen", "screen_watch_start", "screen_watch_stop", "screen_watch_add"}),
    (r"\b(window|maximi[sz]e|minimi[sz]e|move|resize|terminal|clipboard|copy|paste)\b",
     {"window", "run_in_terminal", "clipboard"}),
    (r"\b(install|uninstall|package|extension)\b", {"install_packages", "install_gnome_extension"}),
    (r"\b(text me|telegram|notify me)\b", {"text_me"}),
    (r"\b(habit|streak)\b", {"log_habit", "habit_status", "list_habits"}),
    (r"\b(macro|record (?:my|these) steps|replay)\b", {"macro_record_start", "macro_record_stop", "macro_list", "macro_replay"}),
    (r"\b(translate|in hindi|in english|in spanish|in french)\b", {"translate"}),
    (r"\b(dictat|type (?:this|that|what i say|it))\w*", {"dictate", "type_text"}),
    (r"\b(shortcut|shortcuts|learned|taught yourself|when i say|make that a|save that as|macro)\b",
     {"learned_shortcuts", "shortcut"}),
    (r"\b(brief|shorter|longer answers|detailed|call me|address me|quiet hours|vip|mute|stop announcing|don'?t (?:read|announce)|"
     r"settings|preferences?|prefer|i like|speak less|talk less|be more|acknowledg\w+|confirmations?)\b", {"customize"}),
    (r"\b(habits?|usually|adapt\w*|predict\w*|what have you learned|you (?:learned|noticed))\b", {"predict"}),
    (r"\b(latest|current|currently|right now|news|price of|score|who won|release[ds]?|keep an eye|watch (?:the|for|my)|"
     r"track|real[- ]time|up to date|stock|exchange rate|live)\b", {"research"}),
    (r"\b(debug|stack ?trace|traceback|errors?|failing|failed|fails|crash\w*|exception|tests?|build|logs?|"
     r"doesn'?t work|broke|broken|bug)\b", {"debug", "debug_screen"}),
    (r"\b(how are you doing|performance|analytics|statistics|stats|any problems|how fast|latency|reliable)\b", {"analytics"}),
    (r"\b(mute yourself|stop listening|turn off your mic|your microphone|voice lock|my voice|that was me|only listen)\b",
     {"mute_self", "voice_lock"}),
    (r"\b(disk|space|storage|memory|ram|health|clean ?up|free up|full)\b", {"health"}),
    (r"\b(learn the word|learn this word|remember how (?:i )?say|when you hear|you (?:keep )?mishear\w*|i said .{1,30} not|no,? i said|spell(?:ing)? (?:it|that|my))\b", {"my_words"}),
    (r"\b(pick(?:ed)? up while|while i was muted|when i (?:had you|was) muted|what did you (?:hear|pick up|learn)|what have you heard)\b", {"muted_recap"}),
    (r"\b(what did i miss|catch me up|catch up|anything new|while i was away|what happened)\b", {"catch_up"}),
    (r"\b(undo|revert that|take that back|put it back)\b", {"undo"}),
    (r"\b(this page|this tab|this error|on (?:my|the) screen|what does (?:this|it) say|read this)\b", {"read_screen", "summarize"}),
    (r"\b(git|commit|push|pull request|pr|branch|what changed|changes today)\b", {"git"}),
    (r"\b(we talk(?:ed)?|did we|did i say|conversation|said (?:on|yesterday|last))\b", {"conversation"}),
    (r"\b(summar\w+|tl;?dr|in two minutes|go deeper|the gist|pdf|article)\b", {"summarize"}),
    (r"\b(when i (?:get|reach|arrive)|this is (?:home|office|work)|at home|at the office|place)\b", {"place"}),
    (r"\b(spen[dt]|spending|expenses?|subscriptions?|renew\w*|payments?|budget|money)\b", {"spending"}),
    (r"\b(quiz|flash ?cards?|practi[cs]e|revise|revision|card)\b", {"practice"}),
    (r"\b(backups?|backed up|back up)\b", {"backups"}),
    (r"\b(privacy|offline|online|cloud|what (?:went|was sent)|nothing leaves)\b", {"privacy"}),
    (r"\b(birthday|remember that \w+|about \w+|who is|my (?:friend|manager|mom|mum|dad|sister|brother|wife|husband))\b", {"person"}),
    (r"\b(reply|respond|answer (?:her|him|them)|drafts?|what should i say|send (?:the )?(?:first|second|third|1|2|3))\b",
     {"reply_options", "pending_reply", "draft_message"}),
    (r"\b(cancel (?:it|that|the reply)|send it|send (?:it )?now|don'?t send|stop (?:it|the reply)|waiting|draft|tell \w+ (?:that|i)|"
     r"text \w+|message \w+|write to)\b", {"pending_reply", "draft_message"}),
    # his answer to "who should I reply to?" (autoreply.py): "reply to 1 and 3", "all of them", "skip Sam", "nobody"
    (r"\b(skip (?:all|them|everyone|\w+)|all of them|everyone|sabko|nobody|no one|none of them|reply (?:to )?(?:all|\d)|"
     r"(?:ask me|ask first|don'?t ask|reply mode|auto ?reply|automatic(?:ally)? reply|smart mode))\b",
     {"pending_reply", "customize"}),
    (r"\b(promis\w*|i said i'?d|i told \w+ i'?d|owe)\b", {"promises"}),
    (r"\b(mood|feel\w*|sad|low|tired|stressed|anxious|happy|check.?in|wind.?down|bedtime|sleep|skip tonight|"
     r"family|mom|mum|dad|call home|friends?|quiet|haven'?t talked|weekly|my week|learn(?:ed|t) about me|"
     r"how am i doing)\b", {"care"}),
    (r"\b(gym|workout|trained|chest|legs|back day|ate|eat|had (?:a|some)?|food|protein|lunch|dinner|breakfast|"
     r"where(?:'s| is| did i (?:put|keep))|i (?:put|kept|left) (?:my|the)|bill|bills|recharge|renew\w*|due|"
     r"trip|travel|packing|pack|booking|ticket|copied|clipboard|paste)\b", {"life"}),
    (r"\b(screen ?time|how long (?:was|have) i|time on|wasted|reels|limit)\b", {"screen_time"}),
    (r"\b(exams?|syllabus|revision|revise|study|studying|class|classes|lecture|timetable|taught|professor|teacher|"
     r"viva|interview|placement|learn\w*|japanese|spanish|french|german|korean|language|drill|read (?:it|this|me|aloud)|"
     r"read to me|continue|keep reading|next part)\b", {"study"}),
    (r"\b(redclove|red clove|lead|leads|client|clients|pitch|proposal|paid|tally|earned|spent|arjun|github|stars?|"
     r"issues?|ci|pull requests?|meeting|action items|portfolio|what moved|hackathons?|events?|gdg|fest)\b", {"work"}),
    (r"\b(what did \w+ (?:say|tell|send)|when did \w+|did \w+ (?:say|send|tell)|in (?:my|our) chats?|we talked about|"
     r"(?:he|she|they) said|search (?:my )?(?:chats?|messages)|"
     r"(?:asked|ask|told|tell) (?:chat ?gpt|gpt|grok)|(?:chat ?gpt|gpt|grok) (?:se|ko|ne|pe)|"
     r"(?:with|to|in) (?:chat ?gpt|grok))\b", {"search_chats"}),
    (r"\b(to my phone|on my phone|phone pe|send (?:it|this|that) to (?:my )?phone|handoff)\b", {"send_to_phone"}),
    (r"\b(snippets?|clip (?:that|this|it)|save (?:that|this|what (?:i|you) (?:just )?said)|type my|paste my|insert my)\b",
     {"snippet"}),
    (r"\b(make (?:a|me a) tool|tool (?:that|to|for)|my tools?|approve (?:it|the tool)|use (?:my|the) \w+ tool)\b",
     {"make_tool", "use_tool"}),
    (r"\b(projects?|tasks?|subtasks?|steps?|milestone|progress|how far|break (?:it|\w+) (?:into|down))\b", {"projects"}),
    (r"\b(review my changes|before i commit|what did i change|fix (?:it|the build|the tests)|watch the build|when .* finishes)\b",
     {"debug"}),
    (r"\b(what did i|did (?:the|you)|last (?:week|month|night)|yesterday|earlier|finished|history|what have (?:you|we) done)\b",
     {"past_tasks"}),
    (r"\b(focus|pomodoro|distract|deep work)\b", {"focus"}),
    (r"\b(show me how|teach me|walk me through|guide me|how do i|tour)\b", {"guide", "point_at"}),
    (r"\b(pair|watch my code|review as i (?:code|go))\b", {"pair_mode"}),
    (r"\b(remember|memory|palace|forget)\b", {"forget", "palace_remember", "palace_recall", "palace_list"}),
    (r"\b(second opinion|what do you think rose|ask rose|rose,? what)\b", {"second_opinion"}),
    (r"\b(ghost|incognito|private mode)\b", {"ghost_mode"}),
    (r"\b(semantic|search (?:my )?(?:files|memory))\b", {"semantic_search"}),
    (r"\b(weather|outfit|wear)\b", {"weather_outfit"}),
]
GROUPS = [(re.compile(p, re.I), names) for p, names in GROUPS]
MAX_TOOLS = 40


class Picker:
    def __init__(self, declarations):
        # `behavior` (NON_BLOCKING background tools) only exists in the Live API; the text API rejects it.
        self.by_name = {d.name: d.model_copy(update={"behavior": None}) for d in declarations}
        self.recent: list[set[str]] = []           # tools used in the last few turns

    def used(self, names: set[str]):
        self.recent = (self.recent + [set(names)])[-3:]

    def names_for(self, text: str) -> list[str]:
        want = set(CORE)
        for pattern, names in GROUPS:
            if pattern.search(text or ""):
                want |= names
        for names in self.recent:
            want |= names
        try:
            import adapt
            want |= set(adapt.favourite_tools())                 # what he uses most is always on offer
        except Exception:                                        # noqa: BLE001
            pass
        picked = [n for n in self.by_name if n in want]            # keep declaration order (stable prompts)
        return picked[:MAX_TOOLS]

    def pick(self, text: str) -> list:
        return [self.by_name[n] for n in self.names_for(text)]
