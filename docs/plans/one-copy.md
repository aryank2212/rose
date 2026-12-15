# Plan: one copy of ROSE on this PC

**Why.** The ROSE that runs at login comes from two older folders, not from this repository:
- the assistant: `/run/media/ak/Drive/rose` (the `rose.service` user service);
- Rose Notch: built from `~/Projects/rose-island/windows` and installed to `~/.local/bin`.

Every fix has to be made twice, and the copies have already drifted (personal routines and defaults live only in
the old folder).

**What.**
1. After "Rename the island to Rose Notch" is merged: build and install `rose-notch` from `notch/`, and check that
   the first start moves `~/.config/rose-island` and `~/.local/share/rose-island`, keeps the Claude Code status
   line and hooks working, and keeps WhatsApp linked.
2. Point `rose.service` and the app-grid entry at `assistant/` in this repository (personal settings stay in its
   `.env`, which git ignores).
3. Move personal routines to `assistant/routines/local/` (ignored by git).
4. Archive the two old folders (rename, don't delete) once a week of normal use has passed.

**Done when.** After a reboot ROSE and Rose Notch start from this repository, "Rose, what time is it?" is
answered, and the old folders are no longer used by anything (`lsof`, the service file and the desktop entries).

## Progress

- [x] Personal routines load from `assistant/routines/local/` (git ignores it); the three are copied there.
- [x] `assistant/.venv` copied from the old folder (same packages); `notch/` built from this repository.
- [x] Rose Notch's settings and WebKit data are already under the new names, with links at the old paths.
- [x] `assistant/.env` copied from the old folder (by the owner: it holds the keys).
- [x] Switched over (30 Oct): `rose-notch` installed, desktop entries and icons renamed, `rose.service` and the
      `rose` command point here. The first start moved the data folder and left links at the old paths. ROSE
      answered a typed question; the Claude Code status line runs; WhatsApp's gateway kept its link.
- [ ] Re-add the Chrome extension from `assistant/chrome_extension` (it still loads from the old folder).
- [ ] After a reboot: both start on their own.
- [ ] Archive the old folders after a week.
