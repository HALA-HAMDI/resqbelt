#!/bin/bash
cd ~/resqbelt/v2x
for bg in 20 40; do
  for prio in 0 1; do
    d=results/sweep_bg${bg}_p${prio}
    sudo pkill sumo; sudo mn -c > /dev/null 2>&1
    sudo -E python3 topo.py --run-dir $d --bg-mbps $bg --prio $prio > /tmp/sweep_last.log 2>&1
    echo "=== background ${bg} Mbit/s, prio=${prio} ==="
    python3 quick_report.py $d 2>&1 | grep -E "POOLED|BG|ECALL|Error|Traceback"
  done
done
