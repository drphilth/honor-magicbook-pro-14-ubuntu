#!/usr/bin/env bash
# build.sh — produce the corrected DSDT for the Honor MagicBook Pro 14 2025 (FMB-P).
#
# Input handling, --out/--dsl/--table options, work dir and SKU detection follow
# colorcube's port of this script (René Fritz and the Linux-on-Honor-Magicbook-14-Pro
# contributors, https://github.com/colorcube/Linux-on-Honor-Magicbook-14-Pro, dsdt/build.sh).
# Needs a current iasl (acpica-tools), python3 and perl.
#
# Usage:
#   sudo dsdt/build.sh                     # THIS machine's firmware DSDT (must be stock)
#   dsdt/build.sh --table path/to/DSDT     # a raw stock table (sysfs copy, acpidump -b dsdt.dat)
#   dsdt/build.sh --dsl path/to/stock.dsl  # a stock disassembly (e.g. dsdt/reference/.../original/)
#   options: --out DIR (default dsdt/patched)  --no-touchscreen  --no-derive
#   IASL=/path/to/iasl dsdt/build.sh ...   # use a specific iasl
#
# Without --table/--dsl, dsdt/original/DSDT (or dsdt.dat) is used if present, else
# /sys/firmware/acpi/tables/DSDT. The input must be the UNMODIFIED firmware table: while
# an override is active, /sys shows the overridden table, which is refused.
#
# Output (in --out):
#   dsdt.global.aml, dsdt.chinese.aml   corrected tables for both BIOS SKUs: the input's SKU
#                                       is built, the other derived (unless --no-derive)
#   dsdt.aml, dsdt.dsl                  the input SKU's table and patched source
#   clean-fix.patch                     source diff stock -> patched (review this!)
set -euo pipefail

HERE=$(cd "$(dirname "$0")" && pwd)
OUT="$HERE/patched"
IASL=${IASL:-iasl}
IN_TABLE="" IN_DSL="" TOUCHSCREEN=1 DERIVE=1

die() { echo "FATAL: $*" >&2; exit 1; }
log() { echo ">> $*"; }

while [ $# -gt 0 ]; do
  case $1 in
    --table) [ $# -ge 2 ] || die "--table needs a file"; IN_TABLE=$2; shift 2 ;;
    --dsl)   [ $# -ge 2 ] || die "--dsl needs a file";   IN_DSL=$2;   shift 2 ;;
    --out)   [ $# -ge 2 ] || die "--out needs a directory"; OUT=$2;   shift 2 ;;
    --no-touchscreen) TOUCHSCREEN=0; shift ;;
    --no-derive) DERIVE=0; shift ;;
    -h|--help) sed -n '2,/^set -e/p' "$0" | sed '$d; s/^# \{0,1\}//'; exit 0 ;;
    *) die "unknown option $1 (see --help)" ;;
  esac
done
[ -z "$IN_TABLE" ] || [ -z "$IN_DSL" ] || die "pass either --table or --dsl, not both"

command -v "$IASL" >/dev/null 2>&1 || die "iasl not found (install acpica-tools, or set IASL=)"
command -v python3 >/dev/null 2>&1 || die "python3 not found"
command -v perl    >/dev/null 2>&1 || die "perl not found"
WORK=$(mktemp -d); trap 'rm -rf "$WORK"' EXIT
mkdir -p "$OUT"

# ------------------------------------------------------------------ [1] input -> stock.dsl
if [ -n "$IN_DSL" ]; then
  [ -r "$IN_DSL" ] || die "cannot read $IN_DSL"
  log "[1] stock disassembly: $IN_DSL"
  cp "$IN_DSL" "$WORK/stock.dsl"
else
  if [ -z "$IN_TABLE" ]; then
    # Old layout first (acpidump -b writes dsdt.dat, not DSDT), then the live table.
    for f in "$HERE/original/DSDT" "$HERE/original/dsdt.dat" /sys/firmware/acpi/tables/DSDT; do
      [ -e "$f" ] && { IN_TABLE=$f; break; }
    done
    [ -n "$IN_TABLE" ] || die "no input table: pass --table/--dsl (no /sys/firmware/acpi/tables/DSDT here)"
  fi
  [ -r "$IN_TABLE" ] || die "cannot read $IN_TABLE (run with sudo, or pass --table/--dsl)"
  cp "$IN_TABLE" "$WORK/stock.dat"
  log "[1] disassemble stock DSDT ($IN_TABLE)"
  "$IASL" -p "$WORK/stock" -d "$WORK/stock.dat" >"$WORK/disasm.log" 2>&1 \
    || { grep -v -E "^(Intel ACPI|ASL\+ Optimizing|Copyright|$)" "$WORK/disasm.log" | tail -15 >&2 || true
         die "iasl -d failed on $IN_TABLE"; }
fi
STOCK=$WORK/stock.dsl
P=$WORK/patched.dsl

# Firmware OEM revision (0x02 on BIOS 1.13/1.16/1.17/1.18). The override must carry a
# HIGHER one or the kernel ignores it, so derive it from the input instead of hard-coding.
REV=$(sed -n 's/^DefinitionBlock ("", "DSDT", 2, "HONOR", "ARL", \(0x[0-9A-Fa-f]*\))$/\1/p' "$STOCK" | head -1)
[ -n "$REV" ] || die "input is not an FMB-P DSDT (expected OEM HONOR / table ARL)"
# Refuse an already-corrected table (ours: injected TD_P; denis-bb's: NFC0 removed), e.g. a
# /sys/firmware/acpi/tables/DSDT read while an override was active.
if grep -q 'Name (TD_P, Package' "$STOCK" || ! grep -q 'Device (NFC0)' "$STOCK"; then
  die "input is an already-patched table (was an override active when you dumped it?).
       Pass the stock table with --table/--dsl, or boot once without the override."
fi
NEW_REV=$(printf '0x%08X' $((REV + 1)))

# BIOS SKU from the GNVS base: the global and Chinese BIOSes differ only in six NVS base
# addresses (see step [7]); the same signature honor-fmbp-dsdt-select matches on.
if   grep -q 'OperationRegion (GNVS, SystemMemory, 0x67E09018' "$STOCK"; then SKU=global OTHER=chinese
elif grep -q 'OperationRegion (GNVS, SystemMemory, 0x67E19018' "$STOCK"; then SKU=chinese OTHER=global
else die "unknown BIOS SKU (GNVS base not recognised) — re-audit before shipping"; fi
log "input SKU: $SKU"
cp "$STOCK" "$P"

# ------------------------------------------------------------------ [2] the fixes
#    NFC0 ran GNUM(0x0014080A) at table-load -> GINF AE_AML_INTERNAL -> DSDT load aborts.
#    BIOS 1.17 fixed this upstream by moving the call into NFC0._CRS (still runs, but only
#    on demand, not at load) — detect that and skip. The statement text is identical in both
#    places, so tell them apart by nesting depth: iasl indents 4 spaces per level, and only a
#    statement directly in the Device (NFC0) body (device indent + 4) runs at table load; the
#    1.17 copy sits one level deeper inside the method and must be left alone.
body=$(awk '/^ *Device \(NFC0\)$/ { match($0, /^ */); print RLENGTH + 4; exit }' "$P")
pad=$(printf '%*s' "$body" '')
n=$(grep -c "^${pad}INT1 = GNUM (0x0014080A)\$" "$P" || true)
case $n in
  1) log "[2] THE FIX — remove NFC0 load-time GNUM call (keeps the device intact)"
     sed -i "/^${pad}INT1 = GNUM (0x0014080A)\$/d; /^${pad}CreateWordField (SBGF, 0x17, INT1)\$/d" "$P" ;;
  0) grep -q 'GNUM (0x0014080A)' "$P" \
       || die "NFC0 GNUM (0x0014080A) not found at all — unknown BIOS, re-audit before shipping"
     log "[2] NFC0 already fixed by this BIOS (GNUM no longer runs at table load) — skipping" ;;
  *) die "expected at most one load-time NFC0 GNUM call, found $n — BIOS changed, re-audit" ;;
esac

#    The DSDT has NO power/reset method for the FocalTech panel (verified). Power is pure
#    GPIO: line 108 (GPP_A_12, desc 0x0014040C) = power-enable, line 130 (GPP_E_2, 0x00140482)
#    = reset-release (GNUM-verified). Driving them in _INI runs too early -> pinctrl clobbers
#    it. Instead inject a PowerResource (PWRR) whose _ON drives them (SPMV pad-mode + SGOV
#    value, the firmware's own pattern), referenced by the panel _PR0 -> the OS runs _ON when
#    it powers the device to D0 (after pinctrl, before i2c_hid probes). See
#    inject-touchscreen-power.py.
if [ "$TOUCHSCREEN" = 1 ]; then
  log "[2b] TOUCHSCREEN FIX — ACPI PowerResource (_PR0/_ON) to power the FTSC1000 panel"
  python3 -I "$HERE/inject-touchscreen-power.py" "$P"
else
  log "[2b] touchscreen PowerResource skipped (--no-touchscreen)"
fi

log "[3] bump DSDT OEM revision $REV -> $NEW_REV (required for initrd override to apply)"
sed -i "s/^\(DefinitionBlock (\"\", \"DSDT\", 2, \"HONOR\", \"ARL\", \)$REV)/\1$NEW_REV)/" "$P"
grep -q "\"ARL\", $NEW_REV)" "$P" || die "OEM revision bump failed"

log "[4] remove references unrepresentable in a standalone DSDT (toolchain-forced,"
echo "       NOT behavioural — all are dead/SSDT-injected; see docs/dsdt-root-cause.md)"
#    (a) 13 unused EFUN.CRFI externals (declared, never referenced)
sed -i '/External (.*EFUN\.CRFI/d' "$P"
#    (b) 4 XHCI _PS0/_PS3 PS0X/PS3X externals (no loaded table defines them -> dead hooks)
sed -i '/External (_SB_\.PC0[02]\.XHCI\._PS[03]\.PS[03]X,/d' "$P"
#    (c) their 4 dead guarded-call blocks: If (CondRefOf (PSnX)) { PSnX () }
perl -0777 -i -pe 's/[ \t]*If \(CondRefOf \(PS0X\)\)\n[ \t]*\{\n[ \t]*PS0X \(\)\n[ \t]*\}\n//g' "$P"
perl -0777 -i -pe 's/[ \t]*If \(CondRefOf \(PS3X\)\)\n[ \t]*\{\n[ \t]*PS3X \(\)\n[ \t]*\}\n//g' "$P"

# ------------------------------------------------------------------ compile
compile() { # $1 = dsl, $2 = target aml
  local base=${1%.dsl} errs
  # -on: keep the injected ABSOLUTE \_SB.PC00.I2C2.TPL1.PWRR ref in TD_P — the optimizer
  # would shorten it to a bare PWRR NameSeg, which once mis-bound to the stock \_SB.PWRR
  # method at load; harmless for the rest of the as-written source.
  if ! "$IASL" -on -p "$base" "$1" >"$base.log" 2>&1; then
    grep -i -E 'error' "$base.log" >&2 || tail -15 "$base.log" >&2
    die "iasl compile failed for $(basename "$1")"
  fi
  errs=$(grep -o -E '[0-9]+ Errors' "$base.log" | head -1 | cut -d' ' -f1)
  [ "${errs:-0}" = 0 ] || die "iasl reported $errs errors for $(basename "$1")"
  [ -s "$base.aml" ] || die "iasl produced no $(basename "$base").aml"
  cp "$base.aml" "$2"
}

log "[5] compile ($SKU)"
compile "$P" "$WORK/dsdt.$SKU.aml"

log "[6] record the minimal source diff"
diff "$STOCK" "$P" > "$WORK/clean-fix.patch" || true

# ------------------------------------------------------------------ [7] other SKU
#    The FMB-P ships in a global and a Chinese BIOS. Their stock DSDTs are byte-identical
#    EXCEPT for six NVS base-address literals, each 0x00100000 higher on the Chinese unit
#    (verified against denis-bb's reference disassembly, dsdt/reference/honor-fmb-p-dsdt/original/
#    — the ONLY non-checksum differences). None of our fixes touch these, so the other SKU's
#    patched DSDT == this one with the same six swaps (in either direction). The package
#    GNVS-selects the right one at install (honor-fmbp-dsdt-select). The Chinese table is
#    UNTESTED on real Chinese hardware. The assertion below fails the build loudly if a
#    future BIOS changes the DSDT so the deltas no longer apply cleanly.
if [ "$DERIVE" = 1 ]; then
  log "[7] derive the $OTHER-SKU variant (NVS regions shifted by 0x00100000)"
  C=$WORK/other.dsl; cp "$P" "$C"
  while read -r g c; do
    if [ "$SKU" = global ]; then from=$g to=$c; else from=$c to=$g; fi
    n=$(grep -cF "$from" "$C" || true)   # grep -c exits 1 on 0 matches
    [ "$n" -eq 1 ] || die "expected exactly one '$from' in the patched DSDT, found $n.
       The DSDT layout changed — re-audit the global<->Chinese SKU deltas against
       dsdt/reference/honor-fmb-p-dsdt/original/ before shipping a $OTHER AML."
    sed -i "s/$from/$to/" "$C"
  done <<'EOF'
0x67E09018 0x67E19018
0x67E13D18 0x67E23D18
0x67E13F98 0x67E23F98
0x67E13018 0x67E23018
0x67E13E98 0x67E23E98
0x67DEC018 0x67DFC018
EOF
  log "[8] compile the $OTHER variant"
  compile "$C" "$WORK/dsdt.$OTHER.aml"
fi

# Publish only after everything built, so a failed run never leaves a half-updated --out.
cp "$WORK"/dsdt.*.aml "$WORK/clean-fix.patch" "$OUT/"
cp "$WORK/dsdt.$SKU.aml" "$OUT/dsdt.aml"
cp "$P" "$OUT/dsdt.dsl"

log "done:"
for f in "$OUT/dsdt.$SKU.aml" "$OUT/dsdt.$OTHER.aml"; do
  [ "$DERIVE" = 1 ] || [ "$f" = "$OUT/dsdt.$SKU.aml" ] || continue
  printf '   %-40s %s bytes\n' "$f" "$(wc -c < "$f")"
done
echo "   OEM rev: $(grep -m1 DefinitionBlock "$OUT/dsdt.dsl")"
[ "$SKU" = global ] || echo "   NOTE: input is the Chinese SKU; the global table was derived from it"
echo "   review $OUT/clean-fix.patch"
