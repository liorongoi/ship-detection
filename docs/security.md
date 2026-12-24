# Security

What protects the app, how it was checked, and what is left. Checked on 24 December 2026 by the
developer of the app. SRS QUA-3 also asks for an audit by someone who did not write the code; that
has not been done yet.

| Risk | Protection | Checked by |
|---|---|---|
| Another computer or web page uses the service (SEC-1) | It listens on 127.0.0.1 only. Every call needs a secret made at the start, the right host name and our own page as its origin | `test_service.py` |
| Something contacts the outside in air-gapped mode (SEC-2) | One module makes all connections, and refuses while the switch is off. `--air-gapped` removes the switch. The page may load only its own files | `test_online.py`. A whole run under `strace` (import, detection, AIS, shapefile) opened no connection |
| A hostile image, archive, AIS file, orthophoto or backup (SEC-3) | A separate process reads products. Nothing is unpacked outside the library, XML cannot load other files, and a backup is copied row by row into a new database | `test_products.py`, `test_ais.py`, `test_areas.py`, `test_service.py` |
| A model that carries a program (SEC-4) | Only `safetensors` files, whose checksum is in the code | `test_detect.py`, `test_fast.py` |
| Passwords (SEC-5) | There are none: the image providers used need no account | |
| Administrator rights (SEC-6) | The installer writes to the user's own folder | `installer/try.ps1` |
| Known weaknesses in libraries (SEC-8) | `installer/requirements.txt` fixes each version and its checksum. Each installer build stops at a known weakness. `components.txt` in the installed copy lists all libraries and licences | `pip-audit`, `npm audit` |

## Known weaknesses that do not reach the app

- **Pillow 13.0.0, CVE-2026-137940.** Dividing in `ImageMath` can crash. The app does not use
  `ImageMath`. No corrected version exists yet.
- **PyTorch 2.9.1, in the NVIDIA version only.** CVE-2026-4538, CVE-2025-3000, CVE-2025-3001 and
  CVE-2026-24747 are in `torch.load`, `torch.jit`, the loader of `pt2` files and `lstm_cell`. The
  installed app calls none of these. Newer versions that still accept older NVIDIA drivers should
  replace it after a test on such a card.

## Left to do

- Sign the installer (SEC-7). Without a certificate Windows warns before it opens it.
- The independent audit (QUA-3).
