// ROSE runs without a console window: ROSE is the whole UI.
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

fn main() {
    rose_lib::run()
}
