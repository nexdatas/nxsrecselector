#!/usr/bin/env bash
# the test files of the suite groups of test/main.py, i.e. the CI steps,
# used by run.sh and run_pixi.sh: testfiles <group> prints them, or
# test for all of them
testfiles() {
    local FILES
    case "$1" in
        basic)
    	FILES="Selection Selector2 Selector TangoDSItem CheckerItem DSItem ExDSItem
    	       ExDSDict Describer Utils StreamSet Backends WriterConfiguration
    	       TangoHosts BlissScanMeta BlissBackend Converter ConverterXtoY
    	       Converter1to2 Converter2to1 Converter3to2 Converter2to3 CheckerThread
    	       MacroServerPools MacroServerPools2 DynamicComponent CacheConfiguration
    	       ProfileManager ProfileManager2 ProfileManager3 ClientSource" ;;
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
    	echo "unknown test group: $1" >&2 ; return 2 ;;
    esac
    if [ -n "$FILES" ]; then
	for f in $FILES; do echo "test/${f}_test.py"; done
    else
	echo test
    fi
}
