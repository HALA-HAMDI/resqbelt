#!/bin/bash
cd ~/resqbelt/v2x
for i in 1 2 3; do
  d=results/rep_p0_$i
  sudo pkill sumo; sudo mn -c > /dev/null 2>&1
  sudo -E python3 topo.py --run-dir $d --seed $i --wired-mbps 10 --bg-wired-mbps 15 --prio 0 > /tmp/rep_last.log 2>&1
  echo "prio=0 run $i:"; python3 quick_report.py $d 2>&1 | grep -E "ECALL|Traceback"
done
d=results/rep_p1_1
sudo pkill sumo; sudo mn -c > /dev/null 2>&1
sudo -E python3 topo.py --run-dir $d --seed 1 --wired-mbps 10 --bg-wired-mbps 15 --prio 1 > /tmp/rep_last.log 2>&1
echo "prio=1 run 1:"; python3 quick_report.py $d 2>&1 | grep -E "ECALL|Traceback"
