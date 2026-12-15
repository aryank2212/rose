// The Frame: a click-through window the size of the screen that glows along its edge when ROSE needs you
// (an urgent approval, a call) or is working in your browser. The notch window tells it the tone.

import "./frame.css";
import { onEvent } from "../core/bridge";

const frame = document.getElementById("frame") as HTMLElement;

async function main() {
  await onEvent<string | null>("frame-tone", (tone) => {
    if (tone === "warn" || tone === "ok" || tone === "live") frame.dataset.tone = tone;
    else frame.dataset.tone = "";
  });
}

void main();
