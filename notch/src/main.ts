// Rose Notch, Orange: boot the bridge and start the notch.
//
// Everything the old island drew (its pills, cards, chat, drop zone, Spotify, phone link, the circle of unread
// apps) is gone from this window. The ROSE window keeps the settings and the assistant's own pages.

import "./orange/orange.css";
import { Bridge, IS_TAURI } from "./core/bridge";
import { Sound } from "./core/sound";
import { State } from "./core/state";
import { Orange } from "./orange/orange";
import { onLanguageChange, resolveLanguage, setLanguage, systemLanguages } from "./i18n/i18n";

async function main() {
  const root = document.getElementById("root");
  if (!root) return;

  void Sound.preload();

  // Before anything is drawn: fit the page zoom to the display, as the old island did, so sizes mean the same everywhere.
  const dprBefore = window.devicePixelRatio || 1;
  const zoomChanged = await Bridge.fitZoom(dprBefore);
  if (zoomChanged) {
    for (let i = 0; i < 20 && window.devicePixelRatio === dprBefore; i++) {
      await new Promise((r) => setTimeout(r, 25));
    }
  }

  const boot = await Bridge.boot();
  if (boot) State.settings = { ...State.settings, ...boot.settings };
  setLanguage(resolveLanguage(State.settings.language, systemLanguages()));
  onLanguageChange(() => undefined);
  void Bridge.setSystemLanguages(systemLanguages());

  const orange = new Orange(root);
  await orange.start();

  // In a plain browser (npm run dev) every state can be tried from the console: orange.demo("urgent").
  if (!IS_TAURI) (window as unknown as { orange: Orange }).orange = orange;
}

void main();
