# Step 18a - control panel evidence

These are the Playwright captures of the real panel server for every tab in
both themes. They are regenerated with:

```bat
.venv\Scripts\python.exe tools\capture_panel_screenshots.py
```

The script uses the same local `127.0.0.1` server, token and page the desktop
window loads; no remote assets are involved.

Manual checks recorded while building this step:

- The Qt window (`QWebEngineView`, 1120x780, minimum 900x650) loaded the
  panel with all nine navigation buttons and no console errors.
- A real VRM renderer ran with its performance counters enabled. After a
  warm-up, the median frame rate over five-second windows was 30 fps with the
  panel closed and 30 fps with the panel open. The panel adds no timers of its
  own; closing it stops its HTTP server and destroys the web view.
- The full pytest suite (including the Playwright smoke test) passed.

Exact frame rates depend on the machine and the loaded model, so the
comparison matters more than the absolute number.
