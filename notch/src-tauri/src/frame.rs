// The Frame (Orange): a click-through window the size of the screen that glows along its edge when ROSE
// needs you (an urgent approval, a call) or is working in your browser. The notch window decides when, by
// calling `set_frame` with a tone: "warn", "ok", "live", or nothing.
//
// Like the ROSE window it is created at launch, before the notch's own webview (a window made later can come
// up blank). It is never closed: once shown it stays mapped and the page fades the glow in and out, so a
// layer-shell surface is not unmapped and mapped again for every call.

use tauri::{AppHandle, Emitter, Manager, WebviewUrl, WebviewWindow, WebviewWindowBuilder};

use crate::{island, log, platform};

pub const LABEL: &str = "frame";

/// Creates the window, hidden. It turns into a layer surface (or a click-through overlay) before it is first shown.
pub fn setup(app: &AppHandle, screen: &str) {
    let built = WebviewWindowBuilder::new(app, LABEL, WebviewUrl::App("frame.html".into()))
        .additional_browser_args(crate::BROWSER_ARGS)
        .title("ROSE frame")
        .inner_size(800.0, 600.0)
        .decorations(false)
        .transparent(true)
        .shadow(false)
        .resizable(true)
        .always_on_top(true)
        .skip_taskbar(true)
        .focused(false)
        .visible(false)
        .build();
    match built {
        Ok(win) => {
            platform::make_frame_overlay(&win);
            // On Linux the overlay's empty input region does this once the window is mapped; asking before
            // that panics (there is no GDK window yet).
            #[cfg(windows)]
            let _ = win.set_ignore_cursor_events(true);
            place(app, &win, screen);
        }
        Err(err) => log::line(format!("the frame window failed: {err}")),
    }
}

/// Covers the display the notch lives on.
fn place(app: &AppHandle, win: &WebviewWindow, screen: &str) {
    let Some(m) = island::target_monitor(app, screen) else { return };
    let p = *m.position();
    let s = *m.size();
    let _ = win.set_size(tauri::PhysicalSize::new(s.width.max(1), s.height.max(1)));
    let _ = win.set_position(tauri::PhysicalPosition::new(p.x, p.y));
    let (lx, ly) = island::logical_origin(&m);
    platform::pin_to_monitor(win, lx, ly);
}

/// Shows the glow ("warn", "ok", "live") or clears it (None). The window is shown the first time it is needed.
pub fn set_tone(app: &AppHandle, screen: &str, tone: Option<String>) {
    let Some(win) = app.get_webview_window(LABEL) else { return };
    if tone.is_some() {
        place(app, &win, screen);
        if !win.is_visible().unwrap_or(false) {
            let _ = win.show();
        }
        #[cfg(windows)]
        let _ = win.set_ignore_cursor_events(true);
    }
    let _ = app.emit_to(LABEL, "frame-tone", tone);
}
