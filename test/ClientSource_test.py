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
import os
import unittest
from unittest.mock import MagicMock, patch
import xml.etree.ElementTree as et

from nxsrecconfig.Utils import Utils
from nxsrecconfig.Describer import Describer, DSItem
from nxsrecconfig.ProfileManager import ProfileManager
import nxsrecconfig.ProfileManager as ProfileManagerModule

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


class StoringConfigServer(FakeConfigServer):
    """ configuration server storing datasources """

    def __init__(self, datasources):
        FakeConfigServer.__init__(self, dict(datasources))
        self.stored = []
        self.xmlstring = ""

    def storeDataSource(self, name):
        self.stored.append(name)
        self.datasources[name] = self.xmlstring


class FakeSelector(dict):
    """ selector with the preselections """

    def __init__(self):
        dict.__init__(self, {
            "ComponentPreselection": "{}",
            "DataSourcePreselection": "{}",
            "PreselectingDataSources": "[]"})

    def configCommand(self, name, *args):
        return []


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

    def test_sourceMatch(self):
        match = Utils.sourceMatch
        pool = "expchan/ctctrl/35/value"
        # case, tango://, short and full host name
        self.assertTrue(match("tango://haspp08mono.desy.de:10000/" + pool,
                              "haspp08mono:10000/expchan/ctctrl/35/Value"))
        self.assertTrue(match("haspp08mono:10000/" + pool,
                              "haspp08mono.desy.de:10000/" + pool))
        # a source without host: the default tango host
        default = [("haspp08mono.desy.de", 10000)]
        self.assertTrue(match("haspp08mono:10000/" + pool, pool, default))
        self.assertTrue(match(pool, "haspp08mono:10000/" + pool, default))
        self.assertTrue(match(pool, "tango://" + pool.upper(), default))
        # ... and not of another tango host or port
        self.assertFalse(match("haspp08other:10000/" + pool, pool, default))
        self.assertFalse(match(pool, "haspp08mono:10001/" + pool, default))
        self.assertFalse(match("haspp08mono:10000/" + pool, pool, []))
        # the default tango host of TANGO_HOST
        with patch.dict(os.environ, {"TANGO_HOST": "haspp08mono:10000"}):
            self.assertTrue(match("haspp08mono:10000/" + pool, pool))
            self.assertFalse(match("haspp08other:10000/" + pool, pool))
        # aliases with a host
        self.assertTrue(match("tango://haspp08mono.desy.de:10000/mot04/"
                              "position", "haspp08mono:10000/mot04/Position"))
        self.assertTrue(match("haspp08mono:10000/mot04/position",
                              "mot04/position", default))
        self.assertFalse(match("haspp08other:10000/mot04/position",
                               "mot04/position", default))
        # other hosts, domains, ports, IP addresses
        self.assertFalse(match("hosta:10000/" + pool, "hostb:10000/" + pool))
        self.assertFalse(match("hosta.desy.de:10000/" + pool,
                               "hosta.other.org:10000/" + pool))
        self.assertFalse(match("hosta:10000/" + pool, "hosta:10001/" + pool))
        self.assertFalse(match("131.169.1.2:10000/" + pool,
                               "131.170.5.5:10000/" + pool))
        self.assertTrue(match("131.169.1.2:10000/" + pool,
                              "131.169.1.2:10000/" + pool))
        # other devices or attributes
        self.assertFalse(match("hosta:10000/" + pool,
                               "hosta:10000/expchan/ctctrl/36/value"))
        self.assertFalse(match(None, pool))
        self.assertFalse(match("", ""))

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

    def knownSources(self, tangods, datasources, existing=None,
                     defaults=(("haspp08mono.desy.de", 10000),)):
        describer = Describer(FakeConfigServer(datasources))
        sds = describer.dataSources(list(datasources.keys()))
        extangods, exsource = [], {}
        ProfileManager._ProfileManager__findSources(
            tangods, extangods, exsource)
        return ProfileManager._ProfileManager__addKnownSources(
            extangods, sds, existing, defaults)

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

    TEMP_AP_1 = (
        "<?xml version='1.0' encoding='utf8'?><definition>"
        "<datasource type='TANGO' name='temp_ap_1'>"
        "<device name='expchan/tangoattributectctrl/35' member='attribute' "
        "hostname='haspp08mono.desy.de' port='10000' group='__CLIENT__'/>"
        "<record name='value'/>"
        "</datasource></definition>")
    CHANNEL = "tango://haspp08mono.desy.de:10000/expchan/" \
        "tangoattributectctrl/35/value"

    def test_selected_client_before_old_copy(self):
        # the selected datasource with the client, not an older copy
        tangods = [["temp_ap", "temp_ap", self.CHANNEL]]
        for names in (["temp_ap", "temp_ap_1"], ["temp_ap_1", "temp_ap"]):
            datasources = {n: {"temp_ap": TEMP_AP,
                               "temp_ap_1": self.TEMP_AP_1}[n]
                           for n in names}
            with self.subTest(order=names):
                self.assertEqual(
                    self.knownSources(tangods, datasources, ["temp_ap"]),
                    {self.CHANNEL: "temp_ap"})
                # a selected copy with the record wins
                self.assertEqual(
                    self.knownSources(tangods, datasources,
                                      ["temp_ap", "temp_ap_1"]),
                    {self.CHANNEL: "temp_ap_1"})

    def test_record_before_client(self):
        # without a selection: the record match in any order
        tangods = [["temp_ap", "temp_ap", self.CHANNEL]]
        for names in (["temp_ap", "temp_ap_1"], ["temp_ap_1", "temp_ap"]):
            datasources = {n: {"temp_ap": TEMP_AP,
                               "temp_ap_1": self.TEMP_AP_1}[n]
                           for n in names}
            with self.subTest(order=names):
                self.assertEqual(self.knownSources(tangods, datasources),
                                 {self.CHANNEL: "temp_ap_1"})

    def test_last_of_equal_records(self):
        # two copies with the same record: the last one, as before the
        # client sources
        copy2 = self.TEMP_AP_1.replace("temp_ap_1", "temp_ap_2")
        tangods = [["temp_ap", "temp_ap", self.CHANNEL]]
        self.assertEqual(
            self.knownSources(tangods, {"temp_ap_1": self.TEMP_AP_1,
                                        "temp_ap_2": copy2}),
            {self.CHANNEL: "temp_ap_2"})
        self.assertEqual(
            self.knownSources(tangods, {"temp_ap_2": copy2,
                                        "temp_ap_1": self.TEMP_AP_1}),
            {self.CHANNEL: "temp_ap_1"})
        # both selected: the last one as well
        self.assertEqual(
            self.knownSources(tangods, {"temp_ap_1": self.TEMP_AP_1,
                                        "temp_ap_2": copy2},
                              ["temp_ap_1", "temp_ap_2"]),
            {self.CHANNEL: "temp_ap_2"})

    def test_record_case(self):
        source = "haspp08mono:10000/p08/motor/exp.04/position"
        tangods = [["sl1h", "sl1h", source]]
        self.assertEqual(self.knownSources(tangods, {"sl1h": SL1H}),
                         {source: "sl1h"})

    def test_other_tango_host(self):
        tangods = [["temp_ap", "temp_ap",
                    "tango://haspp08other:10000/expchan/"
                    "tangoattributectctrl/35/value"]]
        self.assertEqual(self.knownSources(tangods, {"temp_ap": TEMP_AP}),
                         {})

    def test_clients_of_tango_datasources_only(self):
        pyeval = (
            "<?xml version='1.0' encoding='utf-8'?><definition>"
            "<datasource type='PYEVAL' name='calc'>"
            "<client source='haspp08mono:10000/expchan/"
            "tangoattributectctrl/35/value'/>"
            "<result>ds.result = 1</result>"
            "</datasource></definition>")
        describer = Describer(FakeConfigServer({"calc": pyeval}))
        self.assertNotIn("clients",
                         json.loads(describer.dataSources(["calc"])[0]))
        tangods = [["temp_ap", "temp_ap", self.CHANNEL]]
        self.assertEqual(self.knownSources(tangods, {"calc": pyeval}), {})

    def test_several_clients(self):
        two = TEMP_AP.replace(
            "</datasource>",
            "<client source='haspp08mono:10000/expchan/"
            "tangoattributectctrl/36/value'/></datasource>")
        ch36 = self.CHANNEL.replace("/35/", "/36/")
        tangods = [["temp_ap", "temp_ap", self.CHANNEL],
                   ["temp_b", "temp_b", ch36]]
        self.assertEqual(self.knownSources(tangods, {"temp_ap": two}),
                         {self.CHANNEL: "temp_ap", ch36: "temp_ap"})

    def test_addKnownSources_record(self):
        # the record of the device itself still matches
        source = "haspp08mono:10000/p08/motor/exp.04/Position"
        tangods = [["sl1h", "sl1h", source]]
        self.assertEqual(
            self.knownSources(tangods, {"temp_ap": TEMP_AP, "sl1h": SL1H}),
            {source: "sl1h"})

    def test_hostless_record_of_default_host(self):
        # a datasource without host reads the default tango host
        pool = "expchan/ctctrl/35/value"
        hostless = TEMP_AP.replace(
            "hostname='haspp08mono' port='10000' ", "").replace(
                "<record name='adc3'/>", "<record name='Value'/>").replace(
                    "p08/pilcscanslave/exp.06", "expchan/ctctrl/35")
        for channel, expected in (
                ("tango://haspp08mono.desy.de:10000/" + pool, "temp_ap"),
                ("tango://haspp08other.desy.de:10000/" + pool, None),
                ("haspp08mono:10001/" + pool, None)):
            with self.subTest(channel=channel):
                tangods = [["temp_ap", "temp_ap", channel]]
                res = self.knownSources(tangods, {"temp_ap": hostless})
                self.assertEqual(res.get(channel), expected)

    def test_record_of_tango_datasources_only(self):
        # a CLIENT datasource with a record like a tango source
        pool = "expchan/ctctrl/35/value"
        client = ("<?xml version='1.0'?><definition>"
                  "<datasource type='CLIENT' name='c1'>"
                  "<record name='%s'/></datasource></definition>" % pool)
        for channel in ("tango://haspp08mono.desy.de:10000/" + pool, pool):
            with self.subTest(channel=channel):
                self.assertEqual(
                    self.knownSources([["c1", "c1", channel]],
                                      {"c1": client}), {})

    def test_sources_split_once(self):
        # each record, client source and channel split once
        datasources = {}
        for i in range(200):
            datasources["ds%s" % i] = TEMP_AP.replace(
                "name='temp_ap'", "name='ds%s'" % i).replace(
                    "exp.06", "exp.%s" % i).replace("/35/", "/%s/" % i)
        tangods = [["ch%s" % i, "ch%s" % i,
                    "haspp08mono:10000/p08/pilcscanslave/exp.%s/adc3" % i]
                   for i in range(100)]
        describer = Describer(FakeConfigServer(datasources))
        sds = describer.dataSources(list(datasources.keys()))
        extangods, exsource = [], {}
        ProfileManager._ProfileManager__findSources(
            tangods, extangods, exsource)
        original = Utils.splitSource
        with patch.object(Utils, "splitSource",
                          side_effect=original) as split:
            jds = ProfileManager._ProfileManager__addKnownSources(
                extangods, sds, [], [("haspp08mono", 10000)])
        self.assertEqual(len(jds), 100)
        self.assertEqual(jds[tangods[7][2]], "ds7")
        # 200 records, 200 client sources and 100 channels
        self.assertEqual(split.call_count, 500)

    def profileManager(self, datasources):
        server = StoringConfigServer(datasources)
        pm = ProfileManager.__new__(ProfileManager)
        pm._ProfileManager__configServer = server
        return pm, server

    def test_deselected_not_preferred(self):
        # a deselected copy with the record does not win over the selected
        # datasource with the client source
        channel = "tango://haspp08mono.desy.de:10000/expchan/" \
            "tangoattributectctrl/35/value"
        pm, server = self.profileManager(
            {"temp_ap": TEMP_AP, "temp_ap_1": self.TEMP_AP_1})
        with patch.dict(os.environ, {"TANGO_HOST": "haspp08mono:10000"}):
            jds = pm.createDataSources(
                [["temp_ap", "temp_ap", channel]],
                {"temp_ap_1": False, "temp_ap": True})
        self.assertEqual(jds, {channel: "temp_ap"})
        self.assertEqual(server.stored, [])

    def test_preselected_pool_motor_names(self):
        # pool motors with existing datasources of other names: their names
        # in the preselection and in the links of all motor positions
        sl1h = SL1H.replace(
            "<record name='Position'/>",
            "<record name='Position'/><client "
            "source='haspp08mono:10000/motor/omsvme58_exp/4/position'/>")
        motors = [
            ["exp_mot04", "exp_mot04", "tango://haspp08mono.desy.de:10000/"
             "motor/omsvme58_exp/4/Position"],
            ["exp_mot05", "exp_mot05", "tango://haspp08mono.desy.de:10000/"
             "motor/omsvme58_exp/5/Position"]]
        pm, server = self.profileManager({"sl1h": sl1h})
        selector = FakeSelector()
        pm._ProfileManager__selector = selector
        pm._ProfileManager__macroServerName = "ms"
        pm._ProfileManager__syncsnapshot = False
        pm._ProfileManager__writepoolmotorpositions = True
        pm.writeallmotorpositions = True
        pm._ProfileManager__poolMotorDataSources = {}
        components = MagicMock()
        components.components.return_value = [{}]

        def describer(server, tree=False, *args):
            # the components of the preselection without a real server
            return components if tree else Describer(server, tree, *args)
        with patch.dict(os.environ, {"TANGO_HOST": "haspp08mono:10000"}), \
                patch.object(pm, "getPoolMotors", return_value=motors), \
                patch.object(ProfileManagerModule, "Describer",
                             side_effect=describer):
            pm._ProfileManager__addPreselectedComponents([])
        # only the unknown motor is created, with its own name
        self.assertEqual(server.stored, ["exp_mot05"])
        self.assertEqual(
            sorted(json.loads(selector["DataSourcePreselection"])),
            ["exp_mot05", "sl1h"])
        self.assertEqual(pm.poolMotorDataSources(motors),
                         ["sl1h", "exp_mot05"])

    def test_describer_without_xmls(self):
        # the dataSources command fails: each datasource is fetched again
        class FailingServer(FakeConfigServer):
            def __init__(self, datasources):
                FakeConfigServer.__init__(self, datasources)
                self.calls = 0

            def dataSources(self, names):
                self.calls += 1
                if self.calls == 1:
                    raise RuntimeError("timeout")
                return FakeConfigServer.dataSources(self, names)

        describer = Describer(
            FailingServer({"temp_ap": TEMP_AP, "sl1h": SL1H}))
        res = dict((json.loads(ds)["dsname"], json.loads(ds))
                   for ds in describer.dataSources(["temp_ap", "sl1h"]))
        self.assertEqual(res["sl1h"]["record"],
                         "haspp08mono:10000/p08/motor/exp.04/Position")
        self.assertIn("clients", res["temp_ap"])
        self.assertNotIn("clients", res["sl1h"])


if __name__ == '__main__':
    unittest.main()
