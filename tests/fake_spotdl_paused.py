"""Stands in for spotDL when Spotify has paused look-ups for a day: says so, then waits
(SpotiBuild should stop it rather than hang)."""
import sys
import time

if "--version" in sys.argv:
    print("4.6.0")
    sys.exit(0)
print("Your application has reached a rate/request limit. Retry will occur after: 86400", flush=True)
time.sleep(60)
