# Security

What protects the app, how it is checked, and what is left. The app comes from Navalytics,
which was checked on 24 December 2026 and then audited by a reviewer who did not write the code. **The
plug-ins and the change between their libraries were added after that audit, and nobody has audited
them yet.** The workflows were audited on 2 January 2027: see the end.

| Risk | Protection | Checked by |
|---|---|---|
| Another computer, user or web page uses the service (SEC-1) | It listens on 127.0.0.1 only. Every call needs a secret made at the start, the right host name and our own page as its origin. The page gets the secret behind the `#` of its address and sends it in a header, so no other server on the computer receives it | `test_service.py` |
| Something contacts the outside in air-gapped mode (SEC-2) | One module makes all connections, refuses while the switch is off, and knows only the hosts of the providers and the services the operator added. Services on the own network are the one thing that works while the switch is off. `--air-gapped`, also a choice in the installer, removes the switch. OpenVINO can report its use to Google Analytics: the installer leaves that package out, and the worker blocks it where pip has brought it. The page may load only its own files. The Edge or Chrome that makes a PDF of the report gets an empty profile, no proxy and no name of any host. The image library GDAL can itself follow addresses in a file: see the next row | `test_online.py`, `test_rasters.py`. A whole run under `strace` (import, detection, AIS, shapefile) opened no connection, and neither did a PDF with Chromium |
| A hostile image, archive, AIS file, orthophoto or backup (SEC-3) | `rasters.py` opens every image: one named format, no files beside it, no address inside it, and no size, block or number of bands that the satellites do not have. A separate process with a limit on its time and memory reads foreign files. Nothing is unpacked outside the library, and XML cannot load other files. A backup is copied row by row into a new database; each row must have the right form, only paths on a disk are taken over, and orthophotos are written anew. Foreign databases may hold only plain tables | `test_rasters.py`, `test_backup.py`, `test_products.py`, `test_ais.py`, `test_areas.py`, `test_service.py` |
| An algorithm that carries a program (SEC-4) | Plug-ins are found only in the folder that came with the app, never in a library or a backup: these hold only the name and description of one. The service reads `plugin.json` and runs nothing of it. A model file (ONNX) holds no Python, and is loaded only if its checksum is the one in `plugin.json`. The networks of the ship plug-in are safetensors files, which hold no program, with their checksums in its code. A version that the operator trained is loaded only with the checksum that was written down after the training. **Python plug-ins and commands can do whatever a program of this user can, also contact the outside. The app cannot check them, so install only those you trust** | `test_plugins.py`, `test_backup.py` |
| The language model invents facts, or is led by words in the data | It has no access to the database. `facts.py` offers it a few lookups that only read, with choices that are checked, and works out all counts itself. `chat.py` compares each number and image name in an answer with what was looked up, and then has the model compare its answer with the question and the lookups in a second reading. An answer that still fails after two corrections is not shown. It asks the operator if a question is unclear. The page shows an answer as plain words. The second reading can miss something, so the page also shows what was looked up | `test_chat.py` |
| The language model's program (llama.cpp) is reached by others or reaches out | It listens on 127.0.0.1 with a secret of its own, which it gets through its environment. The app checks that the port belongs to its own program before it sends the secret. It runs with `--offline`, without the part that uses other computers, and ends with the app. The model files and the program are checked by their checksums | `test_chat.py`, `installer/try.ps1`, which blocks its way out |
| Passwords (SEC-5) | The image providers need no account. A map service may: its password is kept in `sources.json` beside the library, sealed for the signed-in user of Windows (`sealed.py`), and so is a key that is part of the address, and elsewhere in a file that only this user can read. It is not in a backup, no screen or answer shows it, and both go only to the server they were given for, with the same scheme and port. No error keeps the address that they were sent in, so they are not in the log. Some services want the user and the password inside the address. There the saved address holds only `{user}` and `{password}`, and they are put in when it is asked. **Such an address can still be read by that server's log and by any proxy on the way, and over http by anyone on the network** | `test_map_services.py`, `test_registration.py` |
| A map service leads the app elsewhere | On the own network `internet.py` asks only the server that the operator typed. On the internet, which needs the switch and https, the answer of a service may name another server for its pictures. That one is asked without the password and the key. In both cases the name is looked up, all its addresses are checked, and the connection goes to the address that was checked, so a name cannot change in between. A service of the internet never leads into the own network, and addresses of the machine itself (link-local) are refused for both. Behind a proxy the proxy looks the name up; the app then refuses only what it can see to be near. Redirects stay on the same server. Answers have a limit on their size and time | `test_map_services.py`, `test_registration.py` |
| A map or an image names a file as its map projection | PROJ would open it, also on a network. From a service only numbers of EPSG are taken, and `rasters.py` refuses an image whose projection names a file | `test_map_services.py` |
| A backup starts a registration | After a restore nothing waits or runs, and no run follows one. What was measured is read as numbers | `test_backup.py` |
| The workflow of a job from a backup contacts something by itself | It is restored paused, and a folder on a network is taken out of it. The operator has to start it again. Files in a watched folder are opened by the same separate process as any foreign file. The service reads only names, sizes and times there, and follows no link, because a link may lead to a network | `test_workflows.py` |
| The catalog damages the operator's own images, or is led out of its folders | Files of a folder are only read, by the separate process for foreign files. Saving an import never writes over a file, and a folder in which the app keeps its own files is refused. Links are not followed, and a product with a link or a Windows junction in it is not saved, because it could bring private files into a shared folder. Every search value is a parameter of the query | `test_catalog.py` |
| Administrator rights (SEC-6) | The installer writes to the user's own folder, and offers no other | `installer/try.ps1` |
| Known weaknesses or changed files in the libraries (SEC-8) | `installer/requirements*.txt` fix each version and its checksum. `installer/check.py` compares the model files with their plug-in and the area package with the approved one. Each installer build stops at a known weakness or a wrong checksum. `components.txt` in the installed copy lists all libraries and licences | `pip-audit`, `npm audit` |

## A server for several people

This is the Linux package, or `visint_service.server`. The rows above hold for it too, except that it
listens to others. The app for one operator has none of these calls.

| Risk | Protection | Checked by |
|---|---|---|
| Somebody without a link uses the app | Every call of the API needs the secret of a person: 256 bits at random, of which only the SHA-256 is stored. It travels behind the `#` of the link, which no browser sends, and then in a header, so another web page cannot make a browser send it. An unknown host name or another origin is refused | `test_shared.py` |
| Somebody listens in, or stands in between | Only HTTPS. The app's own certificate makes the browser warn once, and the person must then compare the fingerprint. **Whoever clicks it away without comparing is not protected from somebody in between.** A certificate of the organisation avoids this | `test_shared.py`, `installer/linux/try.sh` |
| A link gets into wrong hands | A new link stops the old one, and a removed person is out within seconds, also from open pages. Only a download that was prepared before still works for its 5 minutes. **A link does not expire, and it lies in the storage of the browser.** On a computer that several people use, each needs a profile of their own | `test_shared.py` |
| A member does what only an administrator may | Each call that changes something is named for a role in `shared.py`. One that is not named is refused | `test_shared.py` |
| Somebody reads or overwrites files of the server | People reach only the folders that the administrator of the server named, without links that lead out, and their own exchange folder. This is checked when a folder is added in the app, so after taking one away from `--images`, remove it from the catalog and the workflows too. A folder that holds the app or its data, or lies in them, is refused. Files that people send or ask for lie in the exchange folder, and are removed after a day. They are fetched with tickets of 256 bits, which work for 5 minutes. Outside of it the app writes only into the folder that an administrator chose for imports, and never over a file. Image paths of a restored backup must be in the named folders too, and a backup follows no link out of an image | `test_shared.py` |
| Somebody denies what they did | `audit.log` holds each change that somebody asked for, and each call that was refused, with time, person and address. Each decision on a target holds who made it. The user who runs the app can change both | `test_shared.py` |
| A remote administrator uses the server to reach into its network | Map services of the own network, and of the server itself, are asked only if whoever runs the server named them with `--map-servers` | `test_map_services.py` |
| Others on the server read the data | Everything of the app is in one folder with the rights 0700, and new files have 0600. Images in a folder for imports have the rights that they came with | `installer/linux/try.sh` |
| The installation does harm | It refuses to run as root and never calls `sudo`. It compares all checksums before it unpacks, writes only to its own folder, the systemd unit of the user and one line in the crontab, and removes only what carries its mark. It asks systemd to let the services of this user run without a sign-in (`loginctl enable-linger`), and uninstalling leaves that as it is, because other programs may need it. **The checksums lie beside the files, so they show damage, not a forger.** Compare `checksums.txt` with the one on GitHub | `installer/linux/try.sh` |

Not protected: a person with a link can fill the disk with imports or the queue with jobs, and everyone
sees every image of the library. Who must not see each other's images needs a server, or an installation
under another user, of their own.

## Known weaknesses that do not reach the app

- **Pillow 13.0.0, CVE-2026-137940.** Dividing in `ImageMath` can crash. The app does not use
  `ImageMath`. No corrected version exists yet.
- **PyTorch 2.9.1, in the NVIDIA and Linux versions only.** CVE-2026-4538, CVE-2025-3000, CVE-2025-3001 and
  CVE-2026-24747 are in `torch.load`, `torch.jit`, the loader of `pt2` files and `lstm_cell`. The
  installed app calls none of these. Newer versions that still accept older NVIDIA drivers should
  replace it after a test on such a card.

## Left to do

- The limits on time and memory cover the import, the pictures, the orthophotos and the export of
  training data. A detection has none, because it needs much memory itself.
  The limits on the size of an image do apply to it, and the operator can stop it.
- Sign the installer (SEC-7). Without a certificate Windows warns before it opens it.
- Audit the plug-ins, above all those with Python code or a command.

## The audit

A separate review of version 0.2.0 on 24 December 2026, before its release, found 3 weaknesses of
high, 3 of medium and 8 of low severity, all in the handling of crafted files, the secret of the
page and the build of the installer. A second look at the repairs the same day confirmed them and
found 3 smaller points of medium and 5 of low severity, which are repaired too. The protections
above hold the repairs, and the tests named there repeat the attacks.

## The audit of the workflows

On 2 January 2027 the code of the workflows had two reviews of its logic and one of its security, each
by an automated reviewer (Claude) that had not written it. **No person and no outside company
has audited it.** The review of the security was of the code alone: nothing was attacked in a running copy.

It looked at restored plans and items, names in a watched folder, answers of the online catalogue,
calls from other pages, and what reaches the outside, the logs and the file for support. It found
nothing that can be exploited. Three points were hardened:

- A link inside a product folder is not followed, and a linked file in a watched folder is ignored.
- A file that only appears in a watched folder takes the place of a missing image of the library only
  if it is the same product with the same sizes. The operator can still point to another copy.
- The file for support leaves out the names of watched folders and of the files found there.

The catalog as a source of workflows was checked in the same way on the same day. Four points were found
and repaired:

- An image with a position outside of the earth stopped every search of the catalog with an area. It is
  now listed as unusable.
- A link that someone put in the place of a listed image could have led the service to a network. Each
  folder on the way to an image is now checked first.
- A damaged time in a restored backup could have broken the list of workflows. It is now ignored.
- An image with an impossible year stopped searches. It is now refused.

## The audit of the shared server

On 2 January 2027 the server for several people and the Linux package had one review of the code and one
of the security, each by an automated reviewer (Claude) that had not written them. **No person and no
outside company has audited them.** The review of the security was of the code alone: nothing was attacked
in a running server.

The review of the code found two ways around the limits. Both are repaired and have tests:

- A crafted backup could name any file of the server as an image, and a second backup would have given it
  away.
- A page that was open stayed up to date after its person was removed, for as long as a job ran.

The review of the security found one weakness of medium severity: a remote administrator could add a map
service that is the server itself or a machine beside it, and so reach what only the server reaches. Such
services must now be named on the server. Smaller points were repaired too: links inside a folder that is
imported, files named in the projection of an area or AIS file, old files that stayed in the exchange folder,
refused calls that were not in the log, and a link of somebody else that could replace the saved one.
