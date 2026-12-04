# Troubleshoot

## Local instrument not detected

Check the `acquisition.local_instruments` entry in `config.json`: its `instrument_type` must match its `adapter`, and its options must be supported. Then check wiring, power, I²C address, GPIO permissions, and Raspberry Pi interfaces such as 1-Wire. Configuration errors stop startup; a hardware read failure is logged and that instrument is skipped. Inspect logs with:

```bash
sudo journalctl -u data-acquisition.service -b --no-pager
```

If the log says `The platform library 'gpiod' was not found`, rebuild the acquisition environment so it installs the declared Linux dependency:

```bash
cd projects/data-acquisition-platform/python
./deploy.sh
```

After changing hardware or `config.json`, restart acquisition:

```bash
sudo systemctl restart data-acquisition.service
```

## Remote ESP32 readings are missing

The acquisition service starts its HTTP listener when pairing is enabled or an enrolled remote node exists in SQLite. For enrollment, check that `ACQUISITION_PAIRING_TOKEN` is configured with at least 32 characters and matches the ESP32's pairing secret. For telemetry, check that the ESP32 retained its issued node credential and Pi-assigned instrument IDs in NVS and is sending to the Pi's configured `ingestion.host` and `ingestion.port`. Confirm the LAN permits that traffic; inspect logs without printing credentials:

```bash
sudo systemctl status data-acquisition.service
sudo journalctl -u data-acquisition.service -b --no-pager
```

### Enrollment fails before any HTTP request

ESP32 NVS namespaces allow at most 15 characters. `"data-acquisition"` is 16, so `Preferences::begin()` fails and the node cannot load or save its profile; enrollment and telemetry never start. Use `"data-acq"` and enforce the limit with a compile-time assertion. After flashing that fix, enrollment returned HTTP 201 and telemetry returned HTTP 202. This failure is in local storage, not ARP or hostname resolution.

### Pi Ethernet works, Wi-Fi does not

The Pi has a different address on each interface. In the verified setup, `tek-hub.local` resolved to the Pi's Wi-Fi address (`192.168.1.215`); Ethernet used `192.168.1.211`. The ESP32 connects to the endpoint compiled into its firmware. A hostname resolving on another computer does not prove that the ESP32 can resolve it. Test the Pi's Wi-Fi address directly: if that works but `.local` does not, fix mDNS/name resolution; if neither works, check Wi-Fi association, peer isolation, routing, and that the Pi listener is reachable on port `8765`. The NVS fix does not fix network reachability.

The ESP32 must send timezone-aware timestamps and SenML-style name/unit/value records supported by each registered instrument type. Verify that every Pi-assigned instrument ID belongs to the authenticated node. See [Remote ESP32 nodes](../../hardware-configuration/remote-sensors/README.md) for the request format and response codes.

### Pi reaches the ESP32 over Ethernet but not Wi-Fi

When both devices are on the same AP's Wi-Fi, this is ESP32 modem sleep, not routing or isolation. The AP must buffer unicast frames (including ARP and ICMP) for a sleeping station and deliver them on its next DTIM beacon, which can exceed a peer's ping timeout. Traffic that reaches the ESP32 via the Pi's Ethernet interface skips this delay entirely, which is why only the Wi-Fi path fails. Firmware calls `WiFi.setSleep(false)` after `WiFi.mode(WIFI_STA)` to disable modem sleep; confirm the running firmware includes it. Ruled out before landing on this: AP client isolation, Pi firewall rules, `rp_filter`, and AP hairpin forwarding (Pi-to-Pi Wi-Fi traffic through the same AP worked).

## Web shows no data or returns 503

Check that acquisition initialized the database, then verify all services use the same `storage.database_path` in `config.json` and the same `WorkingDirectory`:

```bash
sudo systemctl status data-acquisition.service data-acquisition-web.service
sudo journalctl -u data-acquisition-web.service -b --no-pager
```

The web and notification packages open SQLite read-only and reject missing or unsupported schema versions. The acquisition service must have created the database first; it does not need to be continuously running for the web app to serve existing history.

Open the dashboard's **Operations** page at `/operations` to see node and instrument activity, data freshness, and systemd service/timer states. It is read-only; use the documented SSH/CLI procedures to change configuration or restart services.

## Digest email fails

Verify `email.smtp_host`, `email.smtp_port`, and `email.recipients` in `config.json`, and `SMTP_USER` and `SMTP_PASSWORD` in `.env`, then inspect:

```bash
sudo systemctl start data-acquisition-digest.service
sudo journalctl -u data-acquisition-digest.service -b --no-pager
```

`SMTPServerDisconnected: Connection unexpectedly closed` during `SMTP_SSL` setup means the server closed the connection before authentication or message delivery. Confirm the host and implicit-TLS port (465), check network access from the Pi, and run the [SMTP check](../email-digest/README.md#check-the-smtp-settings). Missing credentials fail before an SMTP connection is attempted.

Don't print or paste SMTP secrets into logs or issue reports.

## Alarm email fails

Alarms use the same email settings as the digest. A failed send leaves the alarm state unchanged, so the next run tries again. Inspect:

```bash
sudo systemctl start data-acquisition-alarm.service
sudo journalctl -u data-acquisition-alarm.service -b --no-pager
```

See [Alarms](../alarms/README.md) for the rule format and state file.
