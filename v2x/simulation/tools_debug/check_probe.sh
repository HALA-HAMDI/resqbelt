#!/bin/bash
cd ~/resqbelt/v2x
for ad in 0 1; do
  d=results/probe_adapt${ad}
  sudo pkill sumo; sudo mn -c > /dev/null 2>&1
  sudo -E python3 topo.py --run-dir $d --seed 1 --bg-mbps 40 --prio 1 --adapt $ad > /tmp/probe_last.log 2>&1
  echo "=== adapt=${ad} ==="
  python3 quick_report.py $d 2>&1 | grep -E "POOLED|BG |CTL|ECALL|Traceback|Error"
done
python3 bins.py probe_adapt0 probe_adapt1
