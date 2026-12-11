# ShareIO → Smart Factory over MQTT (b651)

Smart Factory subscribes to the Mosquitto broker and turns one "running" tag per Rank A machine into a
run / stop history (Machine status page). Hundreds of I/Os, a change seen in under 3 s.

## How ShareIO should publish (fastest)
1. **On change**: publish a tag the moment its value changes. Retained = ON, QoS 1.
   - topic `shareio/<plant>/<tag>`, e.g. `shareio/PC/X100`
   - payload `1` / `0` (also accepted: `true`/`false`, `on`/`off`, `{"v":1}`)
2. **Heartbeat**: every 30 s publish all tags in one message (retained OFF is fine):
   - topic `shareio/<plant>/all`, payload `{"X100":1,"X101":0,...}`
   - Smart Factory files each value under BOTH names, `shareio/PC/all/X100` and `shareio/PC/X100`, so the
     heartbeat keeps the single-tag topics of step 1 alive too. Map the single-tag topic to the machine.

On the LAN a change reaches the server in a few milliseconds; the page refreshes every 5 s.
No value for 90 s (System settings › Machine status › Settings) = "no signal": not a stop, not run.

## Settings in Smart Factory
Machine status › Settings (admin): broker IP, port 1883, user / password, topics `shareio/#`,
then pick each Rank A machine's tag and whether 1 or 0 means running. Saved in data/machstate.json
and the tables ms_signal / ms_event.

## Test without ShareIO
    mosquitto_pub -h <broker> -u <user> -P <pass> -t shareio/PC/X100 -m 1 -r
    mosquitto_pub -h <broker> -u <user> -P <pass> -t shareio/PC/X100 -m 0 -r
