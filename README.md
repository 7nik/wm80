# wm80 — Linux tool for the Deltaco Gaming WM80 mouse

A Linux port of the Windows "Deltaco_Gaming_WM80 V2" configuration software,
written as a Python 3 command-line tool. It uses only the standard library.

The protocol was reverse-engineered from the V2 and V3 driver binaries. The
tested mouse speaks the V3 variant: DPI and status use the V3 layout. The mouse is
configured with 33-byte HID feature reports (report ID `0x0C`) sent to the
2.4 GHz receiver (`248a:5b2f`) or the USB cable (`248a:5b2e`).
**Bluetooth is not supported**: in Bluetooth mode the mouse doesn't expose
the configuration interface.

## Install

```sh
sudo install -m644 70-wm80.rules /etc/udev/rules.d/
sudo udevadm control --reload && sudo udevadm trigger --subsystem-match=hidraw
install -m755 wm80.py ~/.local/bin/wm80      # optional
```

The udev rule lets the logged-in user access the mouse without root.

## Usage

```sh
wm80 status                              # battery %, charging, online
wm80 dpi 800 1600 3200 --current 2       # 1–5 levels, active level
wm80 dpi-list                            # DPI steps the sensor supports
wm80 polling 1000                        # 125 / 250 / 500 / 1000
wm80 keys                                # list buttons and functions
wm80 key forward volume-up               # remap a button
wm80 key top 501600                      # raw 3-byte code
wm80 liftoff 1                           # 1 or 2 mm
wm80 debounce 4                          # ms (even values)
wm80 defaults                            # write the factory profile
wm80 -n dpi 400                          # dry run: print packets only
```

Settings are stored in the mouse itself, so nothing needs to run in the
background.

## What was verified on hardware (2.4G receiver)

| Feature | Status |
|---|---|
| Wake-up / status query | works. The mouse ignores writes until it has been queried (the tool does this automatically) |
| DPI levels + active level | works (V3 layout; the V2 layout is accepted but the mouse ignores the values) |
| Battery level | works (status byte 18 = %, byte 19 = 1 charging / 2 full, V3 driver layout). The value jumps by ±10% between reads |
| Polling rate | works (measured 125 → 1000 reports/s) |
| Button remap | works (tested forward → middle-click) |
| DPI indicator colours | sent, no visible effect seen |
| Lighting effects (`light`) | **not working**: the mouse keeps the effect chosen with its own button |
| Lift-off, debounce, reset, multimedia codes | implemented from the driver, not tested |
| Macros, power-saving timer | not implemented |

The mouse doesn't report a sensor ID, so the tool uses the Windows driver's
built-in default sensor table (PixArt PAW3212: 200–4800 DPI). Use `--sensor`
to override it.

## Protocol notes

```
[0]=0x0C  [1]=0x01  [2]=cmd  [3]=0x00  [4]=seq  [5]=1 write / 0 read
[6]=payload length  [7..]=payload
```

| cmd | meaning | payload |
|---|---|---|
| 0x04 | button | slot (0 L, 1 R, 2 M, 3 back, 4 forward, 5 DPI, 6 top), 3-byte code |
| 0x05 | DPI | `levels \| active<<4`, enabled-level mask, 5 × u16 LE code, zero pad (length 18) |
| 0x06 | DPI colours | 8 × RGB |
| 0x07 | polling | interval ms: 8/4/2/1 |
| 0x08 | lighting | mode, `(brightness+1)<<4 \| (speed+1)`, data |
| 0x09 | lift-off | 1 = 1 mm, 2 = 2 mm |
| 0x0A | debounce | value × 2 ms |
| 0x0B / 0x0C | power management | (not exposed) |
| 0x0E | macro data | (not implemented) |
| 0x0F | factory reset | `FF` |
| 0x20 | status (read) | send with [5]=0, then GET_FEATURE. Reply: [15] sensor id, [18] battery %, [19] charge state, [21] online |

Button codes: `10 xx 00` mouse buttons (01 L, 02 R, 04 M, 08 back,
10 forward), `40 01 00` DPI loop, `50 nn 00` multimedia, `30 32 03`
triple-click, `00 00 00` disabled.
