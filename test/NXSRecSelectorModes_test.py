#!/usr/bin/env python
#   This file is part of nxsrecconfig - NeXus Sardana Recorder Settings
#
#    Copyright (C) 2014-2026 DESY, Jan Kotanski <jkotan@mail.desy.de>
#
#    nexdatas is free software: you can redistribute it and/or modify
#    it under the terms of the GNU General Public License as published by
#    the Free Software Foundation, either version 3 of the License, or
#    (at your option) any later version.
#
#    nexdatas is distributed in the hope that it will be useful,
#    but WITHOUT ANY WARRANTY; without even the implied warranty of
#    MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
#    GNU General Public License for more details.
#
#    You should have received a copy of the GNU General Public License
#    along with nexdatas.  If not, see <http://www.gnu.org/licenses/>.
#
# \file NXSRecSelectorModes_test.py
# unittests for the CreateDataSources command, the SyncSnapshot and
# WritePoolMotorPositions properties and the configuration server module
# mode running Tango Server
#
import unittest
import time
import json

try:
    import tango
except Exception:
    import PyTango as tango

try:
    import ServerSetUp
except Exception:
    from . import ServerSetUp

try:
    import SettingsModes_test
except Exception:
    from . import SettingsModes_test


#: (:obj:`list` <:obj:`str`>) device properties set by the tests
PROPERTIES = [
    "SyncSnapshot", "WritePoolMotorPositions", "CheckDescription",
    "MutedMotorFilters", "DefaultPreselectedComponents",
    "MasterTimer", "MasterTimerFirst", "ValueRefVDS",
    "SyncPoolDataSources",
]


# test fixture
class NXSRecSelectorModesTest(SettingsModes_test.SettingsModesTest):

    def __init__(self, methodName):
        SettingsModes_test.SettingsModesTest.__init__(self, methodName)
        self._sv = ServerSetUp.ServerSetUp()

    def setUp(self):
        SettingsModes_test.SettingsModesTest.setUp(self)
        self._sv.setUp()

    def tearDown(self):
        db = tango.Database()
        db.set_timeout_millis(10000)
        try:
            db.delete_device_property(
                self._sv.new_device_info_writer.name, PROPERTIES)
        except Exception as e:
            print("Cannot delete properties: %s" % e)
        self._sv.tearDown()
        SettingsModes_test.SettingsModesTest.tearDown(self)

    def value(self, rs, name):
        return json.loads(rs.profileConfiguration)[name]

    def names(self, rs):
        return list(json.loads(rs.profileConfiguration).keys())

    def newSettings(self, props):
        """ sets properties of NXSRecSelector and opens it

        :param props: NXSRecSelector properties
        :returns: NXSRecSelector proxy
        :rtype: :class:`tango.DeviceProxy`
        """
        name = self._sv.new_device_info_writer.name
        found = False
        cnt = 0
        while not found and cnt < 1000:
            try:
                rs = tango.DeviceProxy(name)
                time.sleep(0.01)
                rs.set_timeout_millis(25000)
                found = rs.state() == tango.DevState.ON
            except Exception as e:
                print("%s %s" % (name, e))
            cnt += 1
        if not found:
            raise Exception("Cannot connect to %s" % name)

        values = {
            "SyncSnapshot": [False],
            "WritePoolMotorPositions": [False],
            "CheckDescription": [True],
            "MutedMotorFilters": [],
            "DefaultPreselectedComponents": [],
            "MasterTimer": [True],
            "MasterTimerFirst": [False],
            "ValueRefVDS": [True],
            "SyncPoolDataSources": [False],
        }
        for ky, vl in props.items():
            values[ky] = vl if isinstance(vl, list) else [vl]
        db = tango.Database()
        # a busy Tango DB in CI may exceed the default 3s timeout
        db.set_timeout_millis(10000)
        db.delete_device_property(
            name, [ky for ky, vl in values.items() if not vl])
        db.put_device_property(
            name, dict((ky, vl) for ky, vl in values.items() if vl))
        rs.Init()
        return rs


if __name__ == '__main__':
    unittest.main()
