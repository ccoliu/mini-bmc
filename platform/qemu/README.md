# platform/qemu: the MB-PSU100 device model

QEMU has no out-of-tree device API, so the fictional MB-PSU100 PMBus power supply lives here as a
patch series against a pinned QEMU release (`QEMU_REF`: v11.1.3). `build.sh` resets a QEMU checkout
to that tag, applies `patches/*.patch` in order and builds `qemu-system-arm`. The patches are the
source; nothing else in QEMU is changed.

The patches are GPL-2.0-or-later, like QEMU; the rest of the repository is MIT.

## Build and run

```
platform/qemu/build.sh            # -> ~/.cache/mini-bmc-platform/qemu/bin/qemu-system-arm
platform/scripts/run_qemu.sh -device mb-psu100,bus=aspeed.i2c.bus.8,address=0x58,id=psu0
```

In the guest, `i2cget -y 8 0x58 0x8d w` reads READ_TEMPERATURE_1 (`0xf0b4`, 45 °C in LINEAR11).
Readings are QOM properties in milli-units, settable over QMP:
`qom-set /machine/peripheral/psu0 temperature 110000`.

## The patches

| Patch | What it does |
|---|---|
| 0001 `pmbus_device`: `check_limits` hook | Lets a device replace the framework's limit checks |
| 0002 `pmbus_device`: `clear_faults` hook | Lets a device clear its own fault state on CLEAR_FAULTS |
| 0003 `pmbus_device`: write-1-to-clear STATUS | A STATUS write clears the bits written instead of storing the value (not STATUS_BYTE/WORD) |
| 0004 `hw/sensor`: MB-PSU100 model | The device: registers, limits, status bits, fault log |
| 0005 `tests/qtest`: MB-PSU100 test | Register-level tests, no guest needed |

The commit message of each patch explains it in full; 0004 lists every register and default.

## Design decisions

**Two framework hooks.** QEMU's PMBus framework checks limits by comparing raw register words.
That works for DIRECT, but a LINEAR11 word carries its exponent in the top five bits, and the host
chooses the exponent of the limits it writes (Linux normalises the mantissa). 45 °C stored as
N=−2 is `0xF0B4`; a 90 °C limit written as N=−3 is `0xEAD0`; the raw comparison says 45 > 90 and
latches a false fault. With the `check_limits` hook the device decodes both sides first.
CLEAR_FAULTS is handled by the framework before any device code runs, so the device could never
reset its manufacturer-specific fault log; `clear_faults` is called after the framework has
cleared the standard STATUS registers.

**LINEAR11 exponents.** Each reading has a fixed exponent, the smallest that still holds its
range: temperature −2 (0.25 °C, ±256 °C), VIN −5 (1/32 V, up to 32 V), IOUT −4 (1/16 A, room
above the 40 A fault limit), POUT −1 (0.5 W, up to 511 W). VOUT is LINEAR16 with VOUT_MODE −9,
which is read-only: READ_VOUT holds only the mantissa, so another exponent would rescale the
reported voltage. Decoding is done in 64 bits, since a host-written limit with exponent +15
overflows 32.

**Unknown commands.** QEMU's SMBus layer ACKs every byte, so the device cannot NACK. An unknown
command reads as 0xFF and sets STATUS_CML bit 7 and the CML bit of STATUS_WORD, as many real parts
do. The device sets `PB_STATUS_CML` itself: the framework's `pmbus_cml_error()` ORs in
`PMBUS_STATUS_CML`, which is the command code 0x7E, and raises six STATUS_WORD bits (an upstream
bug, still in QEMU master).

**MFR_FAULT_LOG keeps the first fault** since the last CLEAR_FAULTS, which points at the root
cause; faults detected in the same check are logged in the order OT, OC, VIN UV.

**Clearing faults the way Linux does** (Week 8). Linux's PMBus core clears the fault behind every
alarm it reads as set and counts on the chip raising it again while the condition lasts. So the
`clear_faults` hook runs the limit checks again after clearing. The device reports PMBus 1.3
(PMBUS_REVISION 0x33): Linux then clears an alarm by writing its bit to the STATUS register rather
than sending CLEAR_FAULTS, which would also wipe the fault log. QEMU stored such a write as the
new value, so writing OT_WARN cleared OT_FAULT and left OT_WARN set; patch 0003 makes the STATUS
registers write-1-to-clear, as PMBus 1.3.1 Part II section 10.2.4 specifies (sent to qemu-devel on
2026-12-22).

**Known gap: STATUS_BYTE and STATUS_WORD.** 10.2.4 excludes them: their bits should follow the
lower registers (10.2.5). QEMU does not do that. The summary bits stay set until CLEAR_FAULTS, and
a write to either register still stores the value, as upstream does; for STATUS_BYTE that also
clears the high byte of STATUS_WORD.

## Tests

```
cd ~/.cache/mini-bmc-platform/qemu-src/build
make -j4 tests/qtest/qos-test
QTEST_QEMU_BINARY=./qemu-system-arm ./tests/qtest/qos-test \
    -p /arm/imx25-pdk/imx.i2c/i2c-bus/mb-psu100/mb-psu100-tests
```

Ten qos tests on the imx25-pdk I2C bus (the ast2600 controller has no qos driver). Expected
register words are written out by hand, not computed with the device's encoder.
`test_mixed_exponent_limit` was checked to fail with the `check_limits` hook removed. Writing the
tests found two device bugs: OPERATION read as off, and STATUS survived a reset.

## Working on the patches

Develop in a separate worktree, not in `qemu-src` (`build.sh` resets it):

```
git -C ~/.cache/mini-bmc-platform/qemu-src worktree add ~/qemu-dev v11.1.3
cd ~/qemu-dev && git am /var/tmp/mini-bmc/platform/qemu/patches/*.patch
# edit, commit with -s, run scripts/checkpatch.pl, then re-export:
git format-patch v11.1.3 -o <repo>/platform/qemu/patches/
```

Never push from the worktree: its `origin` is QEMU upstream.
