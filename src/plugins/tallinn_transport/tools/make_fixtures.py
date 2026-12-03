"""Dev tool: build the trimmed TTP test fixtures in tests/fixtures/ttp/.

usage (from the repo root):
  python3 src/plugins/tallinn_transport/tools/make_fixtures.py <data dir> tests/fixtures/ttp

<data dir> holds routes.txt and stops.txt from https://transport.tallinn.ee/data/.
Keeps the header, a few SpecialDates rows and the routes listed in ROUTES (in file
order, so inherited fields stay correct), and the stops those routes use, with
inherited stop names written out explicitly.
"""
import os
import sys

ROUTES = {"1", "9", "27", "91", "T1", "T5"}
SPECIAL_SETS = {"1", "2", "3"}

src, dst = sys.argv[1], sys.argv[2]
os.makedirs(dst, exist_ok=True)

lines = open(os.path.join(src, "routes.txt"), encoding="utf-8-sig").read().split("\n")
header = lines[0].split(";")
fld = {h.upper(): i for i, h in enumerate(header)}
out = [lines[0]]
used_stops = set()
authority = num = ""
weekday_rows = 0
i = 1
while i < len(lines):
    line = lines[i]
    i += 1
    parts = line.split(";")
    if len(parts) < 10:
        continue
    if parts[fld["AUTHORITY"]]:
        authority = parts[fld["AUTHORITY"]]
    if authority == "SpecialDates":
        if parts[0] in SPECIAL_SETS or (not parts[0] and weekday_rows == 0):
            weekday_rows += not parts[0]
            out.append(line)
        continue
    if parts[0]:
        num = parts[0]
    times = lines[i]
    i += 1
    if num in ROUTES:
        if parts[0] != num:  # first kept variant row of a route must carry its number
            parts[0] = num
        out.append(";".join(parts))
        out.append(times)
        used_stops.update(s.lstrip("ex") for s in parts[fld["ROUTESTOPS"]].split(",") if s)

with open(os.path.join(dst, "routes.txt"), "w", encoding="utf-8") as f:
    f.write("﻿" + "\n".join(out) + "\n")

slines = open(os.path.join(src, "stops.txt"), encoding="utf-8-sig").read().split("\n")
sfld = {h.upper(): i for i, h in enumerate(slines[0].split(";"))}
sout = [slines[0]]
name = ""
for line in slines[1:]:
    parts = line.split(";")
    if len(parts) < 5:
        continue
    if len(parts) > sfld["NAME"] and parts[sfld["NAME"]]:
        name = parts[sfld["NAME"]]
    if parts[0] in used_stops:
        while len(parts) <= sfld["NAME"]:
            parts.append("")
        parts[sfld["NAME"]] = name
        sout.append(";".join(parts))
with open(os.path.join(dst, "stops.txt"), "w", encoding="utf-8") as f:
    f.write("﻿" + "\n".join(sout) + "\n")
print(f"routes.txt: {len(out)} lines, stops.txt: {len(sout) - 1} stops")
