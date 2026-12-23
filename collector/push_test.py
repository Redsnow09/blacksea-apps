"""Sends one test signal: the region's real schedule with the last hour of its last day flipped. The next real reading replaces it.
Only for trying delivery; run by hand (.github/workflows/push-test.yml) on a group nobody real listens to.
Usage: python push_test.py REGION GROUP"""
import json
import os
import sys
import time
import urllib.request

import push

region, group = sys.argv[1:3]
url = f"https://raw.githubusercontent.com/{os.environ['GITHUB_REPOSITORY']}/data/regions/{region}.json"
doc = json.load(urllib.request.urlopen(url, timeout=20))
days = push.view(doc, time.time())["g"][group]
last = max(days)
days[last] = days[last][:23] + ("n" if days[last][23] == "y" else "y")
key = json.loads(os.environ["FCM_KEY"])
auth = push.token(key)
t = int(time.time() * 1000)
err = push.send(key["project_id"], auth, f"{region}_{group}", {"r": region, "g": group, "t": str(t), "d": ",".join(f"{d}={c}" for d, c in days.items())})
print("result:", err or "sent", "at", t)
sys.exit(1 if err else 0)
