#!/bin/bash
timeout 25 tshark -i hwsim0 -T fields -e frame.time_relative -e wlan.fc.type_subtype -e wlan.qos.priority -e wlan.da -e frame.len -Y "wlan.fc.type == 2" > /home/azzahamdi/resqbelt/v2x/cap2.txt 2>&1
