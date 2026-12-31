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
""" client sources of TANGO datasources, i.e. <client source="..."/>:
a datasource reading a tango device directly is also the datasource of
the Sardana pool element with this source, without a <name>_<N> copy
"""

import json
import unittest
import xml.etree.ElementTree as et

from nxsrecconfig.Utils import Utils
from nxsrecconfig.Describer import Describer, DSItem
from nxsrecconfig.ProfileManager import ProfileManager

#: (:obj:`str`) a direct tango datasource with the pool element as client
TEMP_AP = (
    "<?xml version='1.0' encoding='utf-8'?><definition>"
    "<datasource type='TANGO' name='temp_ap'>"
    "<device name='p08/pilcscanslave/exp.06' member='attribute' "
    "hostname='haspp08mono' port='10000' group='__CLIENT__'/>"
    "<record name='adc3'/>"
    "<client source='haspp08mono:10000/expchan/tangoattributectctrl/35/"
    "Value'/>"
    "</datasource></definition>")

#: (:obj:`str`) a direct tango datasource without a client
SL1H = (
    "<?xml version='1.0' encoding='utf-8'?><definition>"
    "<datasource type='TANGO' name='sl1h'>"
    "<device name='p08/motor/exp.04' member='attribute' "
    "hostname='haspp08mono' port='10000' group='__CLIENT__'/>"
    "<record name='Position'/>"
    "</datasource></definition>")


class FakeConfigServer(object):
    """ configuration server with the datasources """

    def __init__(self, datasources):
        self.datasources = datasources

    def availableComponents(self):
        return []

    def availableDataSources(self):
        return list(self.datasources.keys())

    def dataSources(self, names):
        return [self.datasources[name] for name in names]


class ClientSourceTest(unittest.TestCase):

    def datasource(self, xml):
        return et.fromstring(xml).find("datasource")

    def test_getClients(self):
        self.assertEqual(
            Utils.getClients(self.datasource(TEMP_AP)),
            ["haspp08mono:10000/expchan/tangoattributectctrl/35/Value"])
        self.assertEqual(Utils.getClients(self.datasource(SL1H)), [])
        xml = TEMP_AP.replace(
            "source='haspp08mono", "source='tango://haspp08mono")
        self.assertEqual(
            Utils.getClients(self.datasource(xml)),
            ["haspp08mono:10000/expchan/tangoattributectctrl/35/Value"])

    def test_sourceForms(self):
        forms = Utils.sourceForms(
            "tango://haspp08mono.desy.de:10000/motor/omsvme58_exp/4/Position")
        self.assertEqual(forms, {
            "haspp08mono.desy.de:10000/motor/omsvme58_exp/4/position",
            "haspp08mono:10000/motor/omsvme58_exp/4/position",
            "motor/omsvme58_exp/4/position"})
        self.assertEqual(Utils.sourceForms("motor/omsvme58_exp/4/position"),
                         {"motor/omsvme58_exp/4/position"})
        self.assertEqual(Utils.sourceForms(None), set())

    def test_DSItem(self):
        item = DSItem("temp_ap", "TANGO", "rec", clients=["a/b/c/d"])
        self.assertEqual(item.clients, ["a/b/c/d"])
        self.assertEqual(DSItem(dsitem=item).clients, ["a/b/c/d"])
        self.assertEqual(DSItem("sl1h", "TANGO", "rec").clients, [])

    def test_describer(self):
        describer = Describer(
            FakeConfigServer({"temp_ap": TEMP_AP, "sl1h": SL1H}))
        res = {}
        for ds in describer.dataSources(["temp_ap", "sl1h"]):
            js = json.loads(ds)
            res[js["dsname"]] = js
        self.assertEqual(
            res["temp_ap"]["record"],
            "haspp08mono:10000/p08/pilcscanslave/exp.06/adc3")
        self.assertEqual(
            res["temp_ap"]["clients"],
            ["haspp08mono:10000/expchan/tangoattributectctrl/35/Value"])
        # descriptions without clients are unchanged
        self.assertNotIn("clients", res["sl1h"])

    def knownSources(self, tangods, datasources, existing=None):
        describer = Describer(FakeConfigServer(datasources))
        sds = describer.dataSources(list(datasources.keys()))
        extangods, exsource = [], {}
        ProfileManager._ProfileManager__findSources(
            tangods, extangods, exsource)
        return ProfileManager._ProfileManager__addKnownSources(
            extangods, sds, existing)

    def test_addKnownSources_client(self):
        datasources = {"temp_ap": TEMP_AP, "sl1h": SL1H}
        for source in (
                # the full name of the pool channel in a Sardana record
                "tango://haspp08mono.desy.de:10000/expchan/"
                "tangoattributectctrl/35/value",
                "haspp08mono:10000/expchan/tangoattributectctrl/35/Value",
                "expchan/tangoattributectctrl/35/value"):
            with self.subTest(source=source):
                tangods = [["temp_ap", "temp_ap", source]]
                self.assertEqual(self.knownSources(tangods, datasources),
                                 {source: "temp_ap"})
                self.assertEqual(
                    self.knownSources(tangods, datasources, ["temp_ap"]),
                    {source: "temp_ap"})

    def test_addKnownSources_without_client(self):
        # without the client the pool element is unknown: NXSRecSelector
        # creates a <name>_<N> copy for it
        source = "tango://haspp08mono.desy.de:10000/motor/omsvme58_exp/4/" \
            "position"
        tangods = [["sl1h", "sl1h", source]]
        self.assertEqual(
            self.knownSources(tangods, {"temp_ap": TEMP_AP, "sl1h": SL1H}),
            {})
        # with the pool motor as its client
        sl1h = SL1H.replace(
            "<record name='Position'/>",
            "<record name='Position'/><client "
            "source='haspp08mono:10000/motor/omsvme58_exp/4/position'/>")
        self.assertEqual(
            self.knownSources(tangods, {"temp_ap": TEMP_AP, "sl1h": sl1h}),
            {source: "sl1h"})

    def test_addKnownSources_record(self):
        # the record of the device itself still matches
        source = "haspp08mono:10000/p08/motor/exp.04/Position"
        tangods = [["sl1h", "sl1h", source]]
        self.assertEqual(
            self.knownSources(tangods, {"temp_ap": TEMP_AP, "sl1h": SL1H}),
            {source: "sl1h"})


if __name__ == '__main__':
    unittest.main()
