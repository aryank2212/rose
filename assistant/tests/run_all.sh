#!/usr/bin/env bash
# Runs every Rose test. Safe while Rose is running: a temp memory file, and an isolated Chrome on port 8799.
cd "$(dirname "$0")/.." || exit 1
# ROSE's own settings, shortcuts, habits and measurements live in files: tests use throw-away ones, never yours.
T=$(mktemp -d)
export ROSE_ANALYTICS_DB=$T/analytics.db ROSE_INTERACTION=$T/interaction.json ROSE_SHORTCUTS=$T/shortcuts.json \
       ROSE_PREDICT_STATE=$T/predict.json ROSE_RESEARCH_STATE=$T/research.json ROSE_DEBUG_DIR=$T/debug \
       ROSE_VOICEPRINT=$T/voiceprint.npz ROSE_SPEAKER_MODEL=$T/none.onnx ROSE_HEALTH_STATE=$T/health.json \
       ROSE_PLACES=$T/places.json ROSE_BACKUP_DIR=$T/backups ROSE_MYSTYLE=$T/mystyle.json ROSE_PROMISES=$T/promises.json ROSE_CARE=$T/care.json ROSE_LIFELOG=$T/lifelog.json ROSE_SCREENTIME=$T/screentime.json ROSE_STUDY=$T/study.json ROSE_WORK=$T/work.json ROSE_PORTFOLIO=$T/portfolio.md ROSE_NO_GITHUB=1 ROSE_CHATS_DB=$T/chats.db ROSE_SNIPPETS=$T/snippets.json ROSE_USERTOOLS=$T/tools ROSE_PROJECTS=$T/projects.json
fail=0
for t in tests/test_memory.py tests/test_memory_learn.py tests/test_fastpath.py tests/test_tools_guard.py tests/test_call_routing.py tests/test_call_connect.py tests/test_turn_taking.py tests/test_main_turns.py tests/test_bridge_stale.py tests/test_bridge_resilience.py tests/test_extension_sync.py tests/test_browser_control.py tests/extension/run.py tests/test_call_flow.py tests/test_call_attach.py tests/test_call_conversation.py tests/test_new_features.py tests/test_dashboard.py tests/test_notch.py tests/test_agenda.py tests/test_audio_route.py tests/test_routines_local.py tests/test_notifications.py tests/test_resend_guard.py tests/test_autoreply.py tests/test_reply_modes.py tests/test_mystyle.py tests/test_promises.py tests/test_care.py tests/test_lifelog.py tests/test_study.py tests/test_work.py tests/test_batch6.py tests/test_news.py tests/test_anton_link.py tests/test_snippets_tools.py tests/test_hermes_link.py tests/test_transcriber.py tests/test_call_watch.py tests/test_cell_call.py tests/test_call_language.py tests/test_instagram.py tests/test_mute.py tests/test_observe.py tests/test_words.py tests/test_open_sites.py tests/test_speaker_aware.py tests/test_media_aware.py tests/test_modes.py tests/test_reply_speed.py tests/test_search_engine.py tests/test_noise_veto.py tests/test_quit.py tests/test_analytics_adapt.py tests/test_interaction_shortcuts.py tests/test_research_debug_memory.py tests/test_new_tools.py tests/test_voice_and_more.py tests/test_roadmap.py tests/test_friend_edition.py tests/test_friend_link.py; do
  echo "== $t"; .venv/bin/python "$t" || fail=1
done
.venv/bin/python tests/test_call_attach.py start || fail=1
# The feature kit's own tests (pytest, fakes only; its settings go to temporary folders).
echo "== tests/kit"
if .venv/bin/python -c "import pytest, pytest_asyncio" 2>/dev/null; then
  (cd tests/kit && ../../.venv/bin/python -m pytest -q -p no:cacheprovider .) || fail=1
else
  echo "   the kit tests need pytest: .venv/bin/python -m pip install pytest pytest-asyncio"; fail=1
fi
[ $fail = 0 ] && echo "ALL PASSED" || { echo "SOME TESTS FAILED"; exit 1; }
