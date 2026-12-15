# Rose Notch

The bar at the top of the screen, and the ROSE app's window. It shows what ROSE and your coding agents (Claude
Code, Codex, Gemini CLI and others) are doing, with **Allow / Deny** for anything waiting for approval, and holds
the ROSE window's pages (Assistant), dictation and the Notetaker (Flow), and Rose Notch's own settings (Notch).

It is a fork of [Coucou](https://github.com/Louis-CFM/coucou) by Louis Raillé (MIT, see `LICENSE`), rebranded
as ROSE with its own mark, icon and sounds, and connected to the ROSE assistant. `ROSE-FORK.md` lists every
change.

**Tested on**: Arch Linux (Omarchy) with Hyprland on Wayland. Upstream also targets Windows; this fork has not been
tested there.

## Build and install

Needs Rust (cargo) and Node.js (npm). From this folder:

```bash
npm install
npx tauri build --no-bundle
install -m755 target/release/rose-notch ~/.local/bin/rose-notch
install -m755 target/release/rose-notch-hook ~/.local/bin/rose-notch-hook
rose-notch
```

The top-level `install.sh` does the same. Rose Notch starts at login once "Open at login" is on in General
(it is, by default).

## Tests

```bash
npm test             # the interface (node --test)
npx tsc --noEmit     # types
cd src-tauri && cargo test --release --lib
```

## Connected to ROSE

- **Assistant pages**: the ROSE window, read from the address ROSE writes at start (`$XDG_RUNTIME_DIR/rose.url`).
  If ROSE isn't running, the page says so and can start its service.
- **Chat**: Rose Notch's chat asks ROSE itself, over ROSE's control socket.
- **ROSE's pill**: ROSE reports its requests, tool steps, replies and plans; a plan waiting for approval comes
  up with Allow / Deny.
