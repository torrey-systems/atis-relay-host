# ATIS Relay

<img src="docs/images/logo.png" alt="ATIS Relay logo: a white plane with a leaf-like trail on a dark background" width="96" height="96">

Record aviation ATIS audio on a Raspberry Pi and send unique clips to ATIS Relay. This is a desktop app. You do not need the terminal after install.

Supported hardware: Raspberry Pi 4 or 5 on 64-bit Raspberry Pi OS desktop (Bookworm). An RTL-SDR USB radio is the usual audio source. A USB audio adapter also works.

The installer starts a background recorder. It runs at boot even if nobody signs in, and it restarts if it crashes.

## 1. Download the package

On a computer, open the [Releases](https://github.com/torrey-systems/atis-relay-host/releases) page and download `atis-relay-host_0.2.2_all.deb`. Copy that file onto the Pi (USB stick or the Downloads folder).

![GitHub Releases page for torrey-systems/atis-relay-host, showing the .deb under Assets](docs/images/install-releases.png)

That screenshot is a real Releases page for this public org repo. The row that names who published the tag is cropped out so this guide has no account names.

## 2. Double-click to install

On the Pi, open the `.deb` file. Raspberry Pi OS opens the package installer. Click install and enter your password when asked.

The dialog below is the Debian Bookworm GTK package installer (gdebi), captured under Xvfb. Raspberry Pi OS opens a similar installer when you open the `.deb`.

![Debian Bookworm package installer for atis-relay-host](docs/images/install-deb.png)

If you prefer one line in a terminal:

```bash
sudo apt install ./atis-relay-host_0.2.2_all.deb
```

Run that from the folder that contains the file.

Updates: download the newer `.deb` from Releases and install it the same way. An apt repository is not shipped yet, so the Software updater will not pick this up on its own.

## 3. Open ATIS Relay

Open the Raspberry Pi menu, then Internet (or Other), then **ATIS Relay**. The menu row uses the plane-and-trail logo.

The menu below is Debian Bookworm LXDE under Xvfb, with the same desktop file and icon the `.deb` installs. Raspberry Pi OS uses a similar applications menu.

![Debian Bookworm desktop menu showing ATIS Relay under Internet](docs/images/install-menu.png)

The window looks like this when you add airports:

![ATIS Relay window, step 1, airports and station keys](docs/images/step1-airports.png)

## 4. Add your airport and key

1. Type the airport code (for example `KMYF` or `1G0`).
2. Type the ATIS frequency in MHz (for example `126.9` for KMYF, or `125.45` for KSEE).
3. Paste the station key ATIS Relay sent you. The field hides the key.
4. A second airport is optional. Each airport needs its own key.
5. Click **Next**.

The key is stored only on this Pi, in `/etc/atis-relay/env` (mode 640, owner root, group `atis-relay`). The recorder service and the installing desktop user can read it. It is not world-readable. The app never prints the key.

If a key is already saved, the field says so. Leave it blank to keep the saved key:

![Step 1 with saved station keys](docs/images/step1-saved.png)

## 5. Choose the radio and test it

![Step 2, choose USB radio or USB audio](docs/images/step2-audio.png)

1. Pick **USB radio (RTL-SDR)** or a USB audio device.
2. Click **Test**. You should hear about five seconds of audio.
3. If it is silent, check the USB plug and antenna, then click **Refresh list**.
4. Click **Next**.

A passing test looks like this:

![Step 2 after a successful audio test](docs/images/step2-test.png)

If the radio is an RTL-SDR Blog V4, Raspberry Pi OS Bookworm ships a driver that is too old for it. The window says so and shows an **Install driver** button. Click it once. It needs internet and can take several minutes. It builds the newer driver into `/opt/pi-atc/rtl-sdr` and leaves the system driver alone. Other RTL-SDR radios do not need this step.

## Tuner gain

USB radio capture uses audio-based automatic gain by default. It starts around 28 dB and steps using the recorded clips, so speech is not pinned near full scale. The last chosen gain is kept across restarts.

You do not need to set a gain by hand. If you are troubleshooting, pick a fixed tuner value, or Tuner auto to use the radio's own AGC.

On the audio step, Auto is the default. A dB value holds that gain. Click Test, then Next and Start.

From a terminal:

```bash
atis-relay set-gain auto
atis-relay set-gain tuner
atis-relay set-gain 28
```

You can also set `RTL_GAIN` in `/etc/atis-relay/env` to `auto`, `tuner`, or a tuner value such as `28`. If the value is not one the radio accepts, capture falls back to auto and logs a warning.

## 6. Start

![Step 3, start and stop the recorder](docs/images/step3-start.png)

1. Leave **Start automatically when the Pi turns on** checked if you want it to run at boot, even before anyone signs in.
2. Check **Let ATIS Relay restart this Pi and the recorder remotely** if you want ATIS Relay to be able to restart the Pi, restart the recorder, or reset the USB radio when something is stuck. It is off until you check it, and it saves as soon as you click it.
3. Click **Start**. The window talks to the recorder service. You should not see a password prompt.
4. Status should read **Listening**, then **Uploading** when a new clip is sent.
5. Last upload uses local time, such as `3:05 PM`.
6. If something is wrong, the window shows a short explanation and what to try.

![Step 3 while the recorder is listening](docs/images/step3-listening.png)

If ATIS Relay asks for a restart while that box is unchecked, nothing is restarted. The window shows a red warning with the request and what to do. A request to restart the Pi stays on screen until the Pi has restarted. The other requests clear the next time the recorder starts.

You do not need the terminal or sudo after the package is installed. The app does not change WiFi, hostname, or NetworkManager.

## 7. Stop or change settings

Click **Stop** to pause recording. Status reads **Stopped**. Click **Start** again when you are ready.

![Step 3 after clicking Stop](docs/images/step3-stopped.png)

To change an airport, frequency, or key, click **Back** to the earlier steps, edit the fields, then click **Start** again. Leave a station key blank if you want to keep the one already saved.

If the recorder needs help, the window says so in plain language:

![Step 3 when the recorder needs attention](docs/images/step3-attention.png)

## Status meanings

| Status | Meaning |
|--------|---------|
| Listening | Recording the radio |
| Uploading | Sending a new clip |
| Waiting for setup | Add an airport and key in the app |
| Needs attention | Read the message in the window |
| Stopped | Click Start when you are ready |

## Factory images

The `pi_setup/install.sh` script is only for baking a factory SD image. The desktop `.deb` does not run it and does not start a setup hotspot.

## Uploads

Clips go to `https://atisrelay.com` with `Authorization: Bearer <token>`:

- `POST /api/pi/{airport}/audio` (multipart `file` and `recorded_at`)
- `POST /api/pi/{airport}/heartbeat`
- `GET /api/pi/{airport}/commands` and `POST /api/pi/{airport}/commands/{id}/ack`

## Development

```bash
python3 -m unittest discover -s tests -v
```

GitHub Actions builds `atis-relay-host_<ver>_all.deb` (artifact name `atis-relay-host-deb`).
