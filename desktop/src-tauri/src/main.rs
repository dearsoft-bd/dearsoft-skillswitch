// DearSoft SkillSwitch — Tauri v2 shell with resident system tray.
// The tray keeps the engine status visible and the app resident on window close.
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use tauri::{Manager, SystemTray, SystemTrayEvent, CustomMenuItem, SystemTrayMenu};

fn main() {
    let enforce = CustomMenuItem::new("enforce".to_string(), "Enforce All Now");
    let sync = CustomMenuItem::new("sync".to_string(), "Sync Skills");
    let quit = CustomMenuItem::new("quit".to_string(), "Quit");
    let tray_menu = SystemTrayMenu::new().add_item(enforce).add_item(sync).add_item(quit);

    tauri::Builder::default()
        .system_tray(SystemTray::new().with_menu(tray_menu))
        .on_system_tray_event(|app, event| match event {
            SystemTrayEvent::MenuItemClick { id, .. } => match id.as_str() {
                "quit" => std::process::exit(0),
                "enforce" => { let _ = app.emit_all("enforce", ()); }
                "sync" => { let _ = app.emit_all("sync", ()); }
                _ => {}
            },
            _ => {}
        })
        .setup(|app| {
            let win = app.get_window("main").unwrap();
            // close-to-tray: hide instead of quit
            win.on_window_event(|e| {
                if let tauri::WindowEvent::CloseRequested { api, .. } = e {
                    api.prevent_close();
                    let _ = e.window().hide();
                }
            });
            Ok(())
        })
        .run(tauri::generate_context!())
        .expect("error while running tauri application");
}