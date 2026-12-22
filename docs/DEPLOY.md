# Run Zogan unattended

The bot and the detection run together in one program on the device next to the camera; there is no separate server to host. Telegram is reached by long polling, so the device only needs ordinary internet. What the device needs is to **start on boot and come back by itself** after a crash, a power cut or a lost camera.

## Linux: systemd (Raspberry Pi, Jetson, any Linux box)

Install Zogan into a virtual environment in the project folder first (`python -m venv venv && venv/bin/pip install -e .`), so `venv/bin/zogan` exists.

1. Draw the zones (`zogan zones --source <camera>`) and put the camera in `config/device.yaml`:
   `CAMERA_SOURCE: "rtsp://user:pass@192.168.1.20/stream"`. Keep the password there and not on a command line, which
   other users can read in the process list; make the file private with `chmod 600 config/device.yaml`.
   Without zones, `zogan run` on a live camera stops with an error rather than run with no risk scoring.
2. Edit the two `EDIT` lines in [`deploy/zogan.service`](../deploy/zogan.service): user and project folder.
3. Install and start it:
   ```bash
   sudo cp deploy/zogan.service /etc/systemd/system/
   sudo systemctl daemon-reload
   sudo systemctl enable --now zogan
   journalctl -u zogan -f        # live log;  systemctl status zogan   # is it up?
   ```

It restarts 10 s after any exit, never gives up, and has a **watchdog**: the frame loop checks in with systemd, and if no frame is processed for 60 s (a frozen camera read, a hang), systemd restarts it. `systemctl stop`, a reboot and `docker stop` shut Zogan down cleanly: queued alerts get up to 10 s to go out, then the open clip is finished.

## Windows laptop: Task Scheduler

Install Zogan into `venv` in the project folder first (`.\venv\Scripts\python.exe -m pip install -e .`).

In an **Administrator** PowerShell, from the project folder:

```powershell
.\deploy\install_windows_task.ps1        # camera from CAMERA_SOURCE in config\device.yaml; -Source 0 for a webcam
Start-ScheduledTask ProjectZogan          # start now instead of at the next boot
.\deploy\install_windows_task.ps1 -Uninstall
```

A `-Source` with a password in it is refused: task arguments are readable by other programs.

It starts at boot (no login needed), restarts 10 s after any exit, and logs to `logs\service.log` (over 10 MB it moves to `service.log.1` at the next restart). Add `-DryRun` to see what would be registered. Set the laptop to **never sleep when plugged in**, or detection stops.

## Docker (any Linux box, amd64 or arm64)

```bash
docker build -t zogan .
docker run -d --restart unless-stopped --stop-timeout 30 --name zogan --device /dev/video0 \
  --env-file .env -v "$PWD/config:/app/config" -v "$PWD/logs:/app/logs" zogan
docker logs -f zogan
```

The image runs `zogan run --headless` as a non-root user with CPU-only PyTorch. For an IP camera leave out
`--device` and set `CAMERA_SOURCE` in the mounted `config/device.yaml`, so the password is not in `docker ps`. If the camera gives "permission denied",
add `--group-add $(getent group video | cut -d: -f3)`. `--restart unless-stopped` brings it back after a crash or a
reboot; the systemd watchdog does not apply inside a container, so prefer the systemd setup above on a Pi that runs
nothing else. Secrets stay in `.env`, never in the image.

## Either way
- **Keep the clock right.** A Raspberry Pi has no battery-backed clock: after a power cut without internet it can
  start at the wrong time, and every alert carries that time. Turn on time sync (`sudo timedatectl set-ntp true`),
  and at sites that are often offline add a DS3231 real-time clock module (a few hundred rupees). `zogan health`
  shows the clock, and Zogan messages the operators at startup when it is clearly wrong.
- Only one program may run the bot token: don't also run `zogan bot` by hand.
- Logs don't fill the disk: `logs/alerts.jsonl` rotates at 10 MB keeping 5 backups (`ALERT_LOG_MAX_BYTES`, `ALERT_LOG_BACKUPS`), clips have a disk quota, and systemd's journal rotates itself.
- **Solar or battery site?** Set `MOTION_GATE_ENABLED: true` in `device.yaml`. The detector then skips frames where
  nothing in the view moved, and runs on every frame for 30 s after any motion or elephant (and at least every 2 s
  regardless), so a still view costs a fraction of the CPU. `zogan run` prints the share of frames it ran on when it
  stops. Leave it off where power is not a problem.
- A UPS or battery covers short power cuts. Alerts that can't go out are queued for up to 6 hours.
- A device can't report its own death: put a free [Healthchecks.io](https://healthchecks.io) ping URL in `HEARTBEAT_URL`, and it messages you when the pings stop.
