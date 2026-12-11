#!/bin/bash
cd ~/resqbelt/v2x
for prio in 0 1; do
  d=results/wired_p${prio}
  sudo pkill sumo; sudo mn -c > /dev/null 2>&1
  sudo -E python3 topo.py --run-dir $d --wired-mbps 10 --bg-wired-mbps 15 --prio $prio > /tmp/wired_last_$prio.log 2>&1
  echo "=== wired 10 Mbit/s link, background 15 Mbit/s, prio=${prio} ==="
  grep "wired link" /tmp/wired_last_$prio.log
  python3 quick_report.py $d 2>&1 | grep -E "ECALL|BGW|Error|Traceback"
done
