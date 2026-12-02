# Desktop platforms

| Platform | Native desktop | Install / schema / skill / upgrade |
| --- | --- | --- |
| macOS 13+ Apple Silicon | Released; live desktop verified on the maintainer's Mac | Available |
| macOS 13+ Intel | Same native backend; CI coverage, additional desktop evidence welcome | Available |
| Windows | Win32 and UI Automation in the signed-in desktop session | PowerShell, uv, pipx, npm bridge, Scoop and WinGet manifest |
| Linux X11 | Planned | Portable lifecycle available; no desktop claim |
| Linux Wayland | Planned after compositor/portal capability work | Portable lifecycle available; no desktop claim |

## Windows behavior

The backend uses per-monitor-aware Win32 geometry in physical pixels. Screenshots capture the visible desktop rectangle through GDI. UI Automation supplies semantic controls and exact Chrome tab URLs. Chrome DOM and console commands use the running browser's DevTools. A nonactivating border marks activity and low-level input hooks yield to other input for three quiet seconds. Windows controls access to elevated applications, locked sessions and secure desktops.

The Windows CI jobs exercise real Windows Forms and Chrome windows on x64 and Windows 11 ARM64. The `desktop-windows-*` artifacts include the resulting images and capture coordinates. The extended-desktop check runs with a second display on a disposable runner. See the [CI workflow](../.github/workflows/ci.yml).

## Planned platforms

1. **Linux X11:** AT-SPI2 semantics, XRandR geometry, XTest input and X11 capture. Make session and display availability explicit in `doctor`. Package native dependencies reproducibly.
2. **Wayland:** probe the actual desktop's screenshot/screencast and remote-desktop portals or supported compositor protocols. Represent capabilities individually. Permission/session decisions imposed by the compositor must be explicit; the tool adds no extra ones. No universal Wayland input claim before desktop-specific verification.

These are implementation plans, not completion dates or working backends. Native framework and distribution choices should be checked against official platform documentation when implementation starts.

## Acceptance contract for every port

A port ships only when all of these are demonstrated:

- Actual native desktop discovery, screenshots with accurate sidecars, semantic controls where supported, mouse/keyboard input, and useful capability diagnostics.
- Visible activity, physical-input coordination, and pointer restoration with evidence on the target OS.
- Versioned JSON behavior compatible with existing callers; precise unsupported-feature errors.
- A clean install and an **N−1 → N released-package upgrade**, with a smoke command after the upgrade. Upgrade support is mandatory on every supported architecture and distribution channel.
- Uninstall instructions and a documented previous-version recovery path.
- Native CI plus manual or automated desktop evidence for DPI/scaling, multiple displays and application focus.

Keep common CLI/lifecycle contracts portable. Add `backends/windows` or `backends/linux` only with real implementation; avoid placeholder adapters that imply support. Windows distribution should add PowerShell and WinGet/Scoop channels with upgrades in the same change. Linux should add distro packages only when the team can maintain their upgrades; uv, pipx, pip and the JS bridge already share the portable release path.
