# Tide Tracker Pi

Read [PROJECT_CONTEXT.md](PROJECT_CONTEXT.md) before changing setup, networking,
configuration or the display. It records the Windows checkout at handoff. Check
the current checkout with `git status --short` and inspect the relevant code before
assuming the same files or behavior exist here.

## Working preferences

- Keep replies concise and focused on the question. Give exact commands and say
  whether they run in WSL or on the Pi when that matters.
- Ask before generating visual previews unless the user requests them.
- Follow the surrounding Python style. Use docstrings for functions and classes.
  Add inline comments where timing, hardware behavior or error handling is ambiguous.
- Keep hotspot setup and the configuration page in one Python file, `setup_wifi.py`.
  Keep the page usable offline without external scripts, styles or fonts.
- Update the context document when behavior or design decisions change. Clearly
  distinguish desired behavior, tested behavior and pending hardware checks.

## Hardware and configuration

- Target a Raspberry Pi Zero W, 2.4 GHz Wi-Fi on `wlan0`, Raspberry Pi OS with
  NetworkManager and a Waveshare 7.5-inch V2 monochrome display (800 × 480).
- Keep display refreshes tied to state changes. Avoid simultaneous access by the
  tracker and setup process. Put the panel to sleep after writing.
- Keep `dry_run` out of the web form. Preserve it and unknown JSON keys on save.
  Never send the stored API key to the browser. A blank key keeps the existing one.
- Use temporary fixtures for tests. Use `config.example.json` as the template. Keep real
  credentials out of commits, test output, screenshots and logs. Store home Wi-Fi
  credentials in NetworkManager, separate from application configuration.

## Verification

From the repository root, check syntax without importing GPIO modules or calling APIs.

```sh
python3 -m py_compile app/setup_wifi.py app/tide_tracker.py app/weather_tides_api.py
```

For setup changes, exercise validation and preservation of existing settings with
sample data. Mock network commands and the display for WSL tests. A successful
syntax check alone cannot verify the setup flow. See the Pi checklist in
[PROJECT_CONTEXT.md](PROJECT_CONTEXT.md).

Running setup takes over `wlan0` and can drop SSH. Use a local console or an
independent connection for hardware testing. The tracker's `dry_run` flag skips
physical display output but still allows API requests. It does not disable Wi-Fi
changes in `setup_wifi.py`.
