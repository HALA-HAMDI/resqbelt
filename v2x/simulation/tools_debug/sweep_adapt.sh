#!/bin/bash
cd ~/resqbelt/v2x
for seed in 1 2; do
  for ad in 0 1; do
    d=results/adapt${ad}_s${seed}
    sudo pkill sumo; sudo mn -c > /dev/null 2>&1
    sudo -E python3 topo.py --run-dir $d --seed $seed --bg-mbps 40 --prio 1 --adapt $ad > /tmp/adapt_last.log 2>&1
    echo "=== 40 Mbit/s background, adapt=${ad}, seed=${seed} ==="
    python3 quick_report.py $d 2>&1 | grep -E "POOLED|BG |CTL|ECALL|Traceback|Error"
  done
done
