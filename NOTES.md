# CLabel CT221B: findings (2026-12-26)

## Device
- Direct thermal, 203 dpi (8 dots/mm), label width about 25-54 mm (listings disagree).
- USB ID `28e9:0290` (from clabel-airprint, not yet seen on this PC).
- Bluetooth: classic RFCOMM channel 1, advertises as `CT221B-xxxx`; no pairing needed.

## Protocol
From the vendor Linux filter `rastertolabel` v1.12 (PPD `cupsModelNumber: 20`): plain **TSPL**.

    SIZE 40 mm,30 mm
    GAP 2 mm,0 mm          (continuous: GAP 0 mm,0 mm; black mark: BLINE 2 mm,0 mm)
    DENSITY 8
    SPEED 5
    CLS
    BITMAP 0,0,<width bytes>,<height dots>,1,<raw data>    (bit 1 = white, 0 = black)
    PRINT 1,1

The filter also sends an optional vendor settings frame ("MemoryPrint"):
`DD 00 05 <07|37> 00 01 <0|1> <crc8> DD`. Not needed so far, unverified.

## Sources
- Vendor driver: https://ga.ctaiot.com/ (file on filechitengapp.ctaiot.com,
  sha256 6153fb6a90136f53a01132eb652eeb32e53c5c0f9ccffde4533f27e7afdff30e)
- https://github.com/TheOutdoorProgrammer/clabel-airprint (CUPS wrapper, x86-64)

## Existing software
- `glabels-qt` (in nixpkgs): label editor with CSV merge, prints through CUPS.
- LL Studio (github.com/p2labelstudio/ll-studio): CSV/Excel, TSPL; new, 4 stars,
  no CT221B mention, not in nixpkgs.
- No app found that targets the CT221B.

## Measured on this unit (USB, 50x80 labels)
- Head: 384 dots (48 mm) starting at the label's left edge; 2 mm unprintable on the right.
- `BACKFEED`, `BACKUP`, `FEED` are ignored (no paper movement).
- Closing the lid auto-feeds one label to find the gap. Untested idea: load with power off.
- Status request `ESC ! ?`: no reply read over USB; over Bluetooth it answers with a
  vendor frame `DD 00 06 96 00 01 01 <crc> DD` (meaning unknown).
- Not checked: where 40 mm and narrower labels sit under the head.
