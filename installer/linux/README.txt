NAVALYTICS PLUS FOR A LINUX SERVER
Several people use one server in their browsers, each with a personal link and no password.
Nothing here needs sudo, a password or a network.

WHAT THE SERVER NEEDS
  - Linux on a 64-bit Intel or AMD processor, with glibc 2.28 or newer: RHEL, Rocky or AlmaLinux 8,
    Ubuntu 20.04, Debian 10, or later
  - an NVIDIA card such as the L40S, with a driver of 525.60.13 or newer that already works.
    Only an administrator can install a driver. nvidia-smi shows the one in use.
  - 32 GB of memory and about 100 GB of free disk, better more for many images
  - one ordinary user who owns the app. Do not use root.

INSTALL
  1. Copy this whole folder to the server. For the chat assistant (26 GB more), put these two files into
     it too. They are the same as for Windows. Fetch them on a computer with internet:
       https://huggingface.co/unsloth/Qwen4-35B-A3B-GGUF/resolve/3260a77d6f04ad2a5b227b1915b6a1d148140fad/UD-IQ2_S/Qwen4-35B-A3B-UD-IQ2_S-00001-of-00002.gguf
       https://huggingface.co/unsloth/Qwen4-35B-A3B-GGUF/resolve/3260a77d6f04ad2a5b227b1915b6a1d148140fad/UD-IQ2_S/Qwen4-35B-A3B-UD-IQ2_S-00002-of-00002.gguf
  2. Look whether the server is ready. This changes nothing:
         bash precheck.sh
  3. Install. Name the folders that people may choose images from, and how browsers reach the server:
         bash install.sh --name ships.example.org --images /data/images
     It compares all checksums, tries the algorithms on the graphics card, starts the server, and
     prints the personal link of the first administrator. All options: bash install.sh --help
  4. Open that link, and add the others under Settings, People. Each gets a link of their own.

  The address is https://NAME:8443. If others cannot reach it, an administrator of the server must
  allow TCP port 8443 in its firewall. Nobody can do that without their rights.
  Browsers warn once, because the app made its own certificate. Compare the fingerprint with that of
      ~/navalytics-plus/navalytics-plus show
  or give the certificate of your organisation:
      ~/navalytics-plus/navalytics-plus set --certificate FILE --key FILE

EVERY DAY
      ~/navalytics-plus/navalytics-plus start | stop | restart | status | log | person | set | help

UPDATE
  Run install.sh of the new package with the same --folder. The data, people, settings and algorithms
  that you added stay. If the new version does not start, the one before is put back.

UNINSTALL
      bash uninstall.sh                  removes the app and keeps the data
      bash uninstall.sh --with-data      also removes every library, decision, person and setting

  Removing it leaves one setting of the system: services of this user may run without a sign-in.
  To take it back, if no other program needs it: loginctl disable-linger
