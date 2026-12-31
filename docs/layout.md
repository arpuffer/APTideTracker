# Repository layout

| Checkout | Purpose |
| --- | --- |
| `app/` | One-shot launcher, dashboard, Wi-Fi setup, API and logging code |
| `assets/icons/` | Weather icons |
| `lib/waveshare_epd/` | Bundled Waveshare driver and native libraries |
| `scripts/` | Pi command wrapper, maintenance, optional watchdog and USB console |
| `tests/` | Offline unittest suite |
| `config.example.json` | Development template with no credentials |
| `install.sh`, `uninstall.sh` | Installation and purge entry points |

Run `python3 -B -m unittest` from the checkout root. Run direct application
commands by path, for example `python3 app/run_once.py --help`.

The installer copies the selected modules directly into `/opt/aptidetracker`
and the icons into its `images/icon/` directory. The installed launcher,
configuration, API logs and Pi commands retain their original locations.
