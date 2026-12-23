"""Tries delivery: the region's real schedule with the last hour of its last day flipped, and 40 seconds later the real one again,
so nobody is left with a wrong hour. Run by hand (.github/workflows/push-test.yml). Usage: python push_test.py REGION GROUP"""
import json
import os
import sys
import time
import urllib.request

import push

region, group = sys.argv[1:3]
if region in push.OUD_REGIONS:
    doc = push.oud(region)
else:
    url = f"https://raw.githubusercontent.com/{os.environ['GITHUB_REPOSITORY']}/data/regions/{region}.json"
    doc = json.load(urllib.request.urlopen(url, timeout=20))
v = push.view(doc, time.time())
real = v["g"][group]
last = max(real)
fake = {**real, last: real[last][:23] + ("n" if real[last][23] == "y" else "y")}
key = json.loads(os.environ["FCM_KEY"])
auth = push.token(key)
bad = False
for n, days in ((1, fake), (2, real)):  # just newer than the file they come from: any later real change wins
    if n == 2:
        time.sleep(40)
    at = int(time.time() * 1000)
    err = push.send(key["project_id"], auth, f"{region}_{group}", {"r": region, "g": group, "t": str(v["t"] + n), "d": ",".join(f"{d}={c}" for d, c in days.items())})
    bad |= bool(err)
    print("changed" if n == 1 else "restored", err or "sent", "at", at, flush=True)
sys.exit(bad)
