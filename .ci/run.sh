#!/usr/bin/env bash

echo "run python3-nxsrecselector $1"
# the test files of the suite groups of test/main.py, i.e. the CI jobs
case "$1" in
    basic)
	FILES="Selection Selector2 Selector TangoDSItem CheckerItem DSItem ExDSItem
	       ExDSDict Describer Utils StreamSet Backends WriterConfiguration
	       TangoHosts BlissScanMeta BlissBackend Converter ConverterXtoY
	       Converter1to2 Converter2to1 Converter3to2 Converter2to3 CheckerThread
	       MacroServerPools MacroServerPools2 DynamicComponent CacheConfiguration
	       ProfileManager ProfileManager2 ProfileManager3" ;;
    basicsettings)
	FILES="BasicSettings BasicSettings2 BasicSettings3 SettingsModes" ;;
    basicserver)
	FILES="BasicNXSRecSelector BasicNXSRecSelector2 BasicNXSRecSelector3
	       NXSRecSelectorModes" ;;
    extrasettings)
	FILES="ExtraSettings ExtraSettings2 ExtraSettings3" ;;
    extraserver)
	FILES="ExtraNXSRecSelector ExtraNXSRecSelector2 ExtraNXSRecSelector3" ;;
    all|"")
	FILES="" ;;
    *)
	echo "unknown test group: $1" ; exit 2 ;;
esac
TESTS="test"
if [ -n "$FILES" ]; then
    TESTS=$(for f in $FILES; do echo "test/${f}_test.py"; done)
fi

# coverage only with pytest-cov, e.g. not in ubuntu26.10py
COV=""
if docker exec ndts python3 -c "import pytest_cov" 2> /dev/null; then
    COV="--cov=nxsrecconfig --cov-report=term-missing"
fi
# the memory of the container and its largest processes every minute, e.g.
# for a run killed by the OOM killer: pytest itself or left servers
monitor() {
    # the sleep killed with the monitor, as it keeps the output open
    trap 'kill $SLEEP 2> /dev/null; exit 0' TERM
    while true; do
	sleep 60 &
	SLEEP=$!
	wait $SLEEP
	echo "MEMORY $(date +%T): $(docker stats --no-stream --format '{{.MemUsage}}' ndts 2> /dev/null)," \
	     "processes: $(docker exec ndts ps -e --no-headers 2> /dev/null | wc -l)"
	# grouped by the command with its first arguments: count and memory
	docker exec ndts ps -eo rss=,stat=,args= 2> /dev/null \
	    | awk '{key=$3" "$4" "$5; if ($2 ~ /^Z/) key="<zombie> "$3;
		    n[key]++; m[key]+=$1}
		   END {for (k in n) printf "%d %d %s\n", m[k], n[k], k}' \
	    | sort -rn | head -5 \
	    | awk '{printf "MEMORY   %6d MB %4d x", $1/1024, $2; $1=$2=""; print substr($0, 1, 100)}'
    done
}
monitor &
MONITOR=$!
# -X faulthandler: the traceback of a crash, -v: the last test of a killed run
LOG=$(mktemp)
docker exec ndts python3 -X faulthandler -m pytest -v -p no:cacheprovider $COV $TESTS 2>&1 | tee "$LOG"
ERR=${PIPESTATUS[0]}
kill $MONITOR 2> /dev/null

echo "ERROR: "$ERR

# a crash at the exit only after a pytest summary without failures
if [ "$ERR" = 139 ]; then
    if grep -qE "^=+ .*[0-9]+ passed" "$LOG" && ! grep -qE "^=+ .*[0-9]+ (failed|errors?)\b" "$LOG"; then
	echo "crash at the exit after the passed tests: ignored"
	ERR=0
    fi
fi
rm -f "$LOG"
exit $ERR
