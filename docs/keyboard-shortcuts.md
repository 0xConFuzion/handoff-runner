# Keyboard shortcuts

Press `?` inside the app to open the shortcuts dialog.

## Global

| Shortcut | Action |
| --- | --- |
| `Ctrl`/`Cmd` + `Enter` | Run the enabled handoffs |
| `Ctrl`/`Cmd` + `.` | Stop the active run |
| `Ctrl`/`Cmd` + `S` | Save settings (on the Settings tab) |
| `?` | Open shortcuts and help |
| `Esc` | Close the open dialog |

## Tabs

The tab list supports standard keyboard navigation:

| Key | Action |
| --- | --- |
| `Tab` | Move focus into the tab list |
| `←` / `→` | Previous / next tab |
| `Home` / `End` | First / last tab |

## Queue

A queue row is focusable. When it has focus:

| Key | Action |
| --- | --- |
| `Enter` / `Space` | Preview the handoff |
| `R` | Run only this handoff |
| `Delete` | Delete the handoff (confirmation) |
| `Alt` + `↑` | Move the handoff up |
| `Alt` + `↓` | Move the handoff down |

When focus is inside the row's switch or another input, row shortcuts are not
triggered.

## Dialogs

Dialogs are labelled, trap `Tab`/`Shift+Tab`, focus a safe control first, and
restore focus to the trigger when closed.

- Forms focus their first field.
- Read-only dialogs focus the close button.
- Destructive confirmations focus **Cancel**.
- `Esc` closes unless a draft guard asks for confirmation.
