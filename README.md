# OverAnki

Anki Desktop add-on that displays flashcards in a floating window. It supports card preview and graded reviews, timers, configurable shortcuts, and Russian and English interfaces.

## Install

1. Download `OverAnki-1.0.0.ankiaddon` from [Releases](../../releases).
2. In Anki Desktop, open **Tools → Add-ons → Install from file** and choose the downloaded file.
3. Restart Anki. Open **Tools → OverAnki — Settings…** to configure the overlay.

Global shortcuts and click-through mode require a Linux X11 session. Automatic activation by program uses the Linux process list.

## Build from source

Run this from the repository root:

```sh
(cd anki_overlay_cards && python3 -m zipfile -c ../OverAnki-1.0.0.ankiaddon *.py *.json)
```
