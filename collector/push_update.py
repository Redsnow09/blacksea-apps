"""Tells every phone at once that versions older than MIN have a serious fault (topic "app", understood since 1.5).
Only after the repaired version is out for everybody in Google Play. Run by hand (.github/workflows/push-update.yml).
Usage: python push_update.py MIN_VERSION_CODE"""
import json
import os
import sys

import push

code = int(sys.argv[1])
if not 6 < code < 10_000:
    sys.exit("a version code from 7 up is expected")
key = json.loads(os.environ["FCM_KEY"])
err = push.send(key["project_id"], push.token(key), "app", {"u": str(code)})
print(err or "sent")
sys.exit(bool(err))
