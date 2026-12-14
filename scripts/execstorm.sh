#!/bin/bash
# fork+exec churn: page-table teardown, ASN allocation, TLB shootdown IPIs; no real disk I/O.
# 2026-09-27: wedged the ES47 (SMP) within minutes; the git suite needs ~2 h.
# usage: execstorm.sh [loops]   (default 4; pin with taskset to test one CPU)
n=${1:-4}
for i in $(seq 1 "$n"); do
  ( while :; do /bin/true; /bin/true; /bin/true; /bin/true; done ) &
done
wait
