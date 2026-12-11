#!/bin/bash
cd ~/resqbelt/v2x
for seed in 1 2 3; do
  for mode in binary gradual; do
    d=results/ctl_${mode}_s${seed}
    sudo pkill sumo; sudo mn -c > /dev/null 2>&1
    sudo -E python3 topo.py --run-dir $d --seed $seed --bg-mbps 40 --prio 1 --adapt 1 --ctl-mode $mode > /tmp/ctl_last.log 2>&1
    echo "=== ${mode}, seed ${seed} ==="
    python3 quick_report.py $d 2>&1 | grep -E "POOLED|BG |ECALL|Traceback|Error"
    python3 analyze_ctl.py $d 2>&1 | grep -v -E "^ *car[0-9]|slowest|^results|background started"
  done
done
