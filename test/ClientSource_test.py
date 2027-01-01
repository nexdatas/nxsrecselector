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
import time
import unittest
from unittest.mock import MagicMock, patch
import xml.etree.ElementTree as et

from nxsrecconfig.Utils import Utils
from nxsrecconfig.Describer import Describer, DSItem
from nxsrecconfig.ProfileManager import ProfileManager
from nxsrecconfig.Settings import Settings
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
        self.revision = 1

    @property
    def version(self):
        return "2.28.0.XCS.%s" % self.revision

    def storeDataSource(self, name):
        self.stored.append(name)
        self.datasources[name] = self.xmlstring
        self.revision += 1


class FakeSelector(dict):
    """ selector with the preselections """

    def __init__(self):
        dict.__init__(self, {
            "ComponentPreselection": "{}",
            "DataSourcePreselection": "{}",
            "PreselectingDataSources": "[]",
            "ConfigDevice": "p08/nxsconfigserver/1"})
        self.configserver = None

    def setConfigInstance(self):
        return self.configserver

    def configCommand(self, name, *args):
        return []


class ClientSourceTest(unittest.TestCase):

    def setUp(self):
        # no address lookups of the test host names
        self.addresses = {}
        self.addressPatcher = patch.object(
            Utils, "hostAddress", side_effect=self.addresses.get)
        self.addressPatcher.start()
        self.addCleanup(self.addressPatcher.stop)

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
                     defaults=(("haspp08mono.desy.de", 10000),),
                     clients=True):
        describer = Describer(FakeConfigServer(datasources))
        sds = describer.dataSources(list(datasources.keys()))
        extangods, exsource = [], {}
        ProfileManager._ProfileManager__findSources(
            tangods, extangods, exsource)
        return ProfileManager._ProfileManager__addKnownSources(
            extangods, sds, existing, defaults, clients)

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
        # each client source matches the datasource
        self.assertEqual(self.knownSources(tangods, {"temp_ap": two}),
                         {self.CHANNEL: "temp_ap", ch36: "temp_ap"})
        self.assertEqual(self.knownSources(tangods[1:], {"temp_ap": two}),
                         {ch36: "temp_ap"})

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

    def test_records_of_other_datasources(self):
        # a CLIENT datasource with a record like a tango source: only the
        # same source, as before the client sources
        pool = "expchan/ctctrl/35/value"
        client = ("<?xml version='1.0'?><definition>"
                  "<datasource type='CLIENT' name='c1'>"
                  "<record name='%s'/></datasource></definition>" % pool)
        for channel, expected in (
                ("tango://haspp08mono.desy.de:10000/" + pool, None),
                ("tango://" + pool.upper(), None),
                (pool, "c1"),
                ("tango://" + pool, "c1")):
            with self.subTest(channel=channel):
                self.assertEqual(
                    self.knownSources([["c1", "c1", channel]],
                                      {"c1": client}).get(channel),
                    expected)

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
        pm._ProfileManager__poolMotorCache = None
        pm._ProfileManager__lastDescriptions = {}
        self.setSelector(pm, server)
        return pm, server

    def setSelector(self, pm, server):
        selector = FakeSelector()
        selector.configserver = server
        pm._ProfileManager__selector = selector
        return selector

    def preselect(self, pm, motors):
        """ adds the preselection with the pool motors """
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
        selector = pm._ProfileManager__selector
        # a preselection of the user
        selector["DataSourcePreselection"] = json.dumps({"sl1h": True})
        pm._ProfileManager__macroServerName = "ms"
        pm._ProfileManager__syncsnapshot = False
        pm._ProfileManager__writepoolmotorpositions = True
        pm.writeallmotorpositions = True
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
        # only the unknown motor is created, with its own name; the
        # preselection of the found sl1h of the user is not changed
        self.assertEqual(server.stored, ["exp_mot05"])
        self.assertEqual(json.loads(selector["DataSourcePreselection"]),
                         {"sl1h": True, "exp_mot05": None})
        # found when needed, also by a new profile manager, e.g. after a
        # restart of the server
        with patch.dict(os.environ, {"TANGO_HOST": "haspp08mono:10000"}):
            self.assertEqual(pm.poolMotorDataSources(motors),
                             ["sl1h", "exp_mot05"])
            # the cached datasources of the preselection, no descriptions
            with patch.object(pm, "knownDataSources") as known:
                self.assertEqual(pm.poolMotorDataSources(motors),
                                 ["sl1h", "exp_mot05"])
            known.assert_not_called()
            # a new profile manager, e.g. after a restart of the server
            pm2, _ = self.profileManager(server.datasources)
            pm2._ProfileManager__macroServerName = "ms"
            pm2._ProfileManager__syncsnapshot = False
            pm2._ProfileManager__writepoolmotorpositions = True
            pm2.writeallmotorpositions = True
            with patch.object(pm2, "getPoolMotors", return_value=motors):
                self.assertEqual(pm2.poolMotorDataSources(motors),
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

    def test_mntgrp_channels_without_clients(self):
        # the channels of the measurement group only with their sources:
        # a new datasource, not the one with the client source
        channel = "tango://haspp08mono.desy.de:10000/expchan/" \
            "tangoattributectctrl/35/value"
        pm, server = self.profileManager({"temp_ap": TEMP_AP})
        with patch.dict(os.environ, {"TANGO_HOST": "haspp08mono:10000"}):
            jds = pm.createDataSources([["temp_ap", "temp_ap", channel]],
                                       {}, clients=False)
        self.assertEqual(jds, {channel: "temp_ap_1"})
        self.assertEqual(server.stored, ["temp_ap_1"])

    def test_one_channel_per_datasource(self):
        # two channels of the measurement group with the same device: one
        # datasource each
        full = "tango://haspp08.desy.de:10000/sys/tg_test/1/double_scalar"
        short = "haspp08:10000/sys/tg_test/1/double_scalar"
        tgdouble = SL1H.replace("name='sl1h'", "name='tgdouble'").replace(
            "p08/motor/exp.04", "sys/tg_test/1").replace(
                "Position", "double_scalar").replace(
                    "haspp08mono", "haspp08")
        tangods = [["a", "a", full], ["b", "b", short]]
        self.assertEqual(
            self.knownSources(tangods, {"tgdouble": tgdouble},
                              clients=False),
            {full: "tgdouble"})
        # shared by the sources of the preselection
        self.assertEqual(self.knownSources(tangods, {"tgdouble": tgdouble}),
                         {full: "tgdouble", short: "tgdouble"})
        pm, server = self.profileManager({"tgdouble": tgdouble})
        with patch.dict(os.environ, {"TANGO_HOST": "haspp08:10000"}):
            jds = pm.createDataSources(tangods, {}, clients=False)
        self.assertEqual(jds, {full: "tgdouble", short: "b"})
        self.assertEqual(server.stored, ["b"])
        # unknown sources: one new datasource for the preselection
        pm, server = self.profileManager({})
        with patch.dict(os.environ, {"TANGO_HOST": "haspp08:10000"}):
            jds = pm.createDataSources(tangods, {})
        self.assertEqual(jds, {full: "a", short: "a"})
        self.assertEqual(server.stored, ["a"])

    def test_find_sources(self):
        exsource = {}
        extangods = []
        ProfileManager._ProfileManager__findSources([
            ["a", "a", "TANGO://h:10000/a/b/c/Attr"],
            ["b", "b", "h:10000/alias/Attr"],
            ["c", "c", "a/b/c/Attr"],
            ["d", "d", "alias/Attr"],
            ["e", "e", "h:10000:1/a/b/c/attr"],
            ["f", "f", "a/b/attr"]], extangods, exsource)
        self.assertEqual(exsource["TANGO://h:10000/a/b/c/Attr"],
                         ["h", "10000", "a/b/c", "Attr"])
        self.assertEqual(exsource["h:10000/alias/Attr"],
                         ["h", "10000", "alias", "Attr"])
        self.assertEqual(exsource["a/b/c/Attr"], [None, None, "a/b/c", "Attr"])
        self.assertEqual(exsource["alias/Attr"], [None, None, "alias", "Attr"])
        # no exception, no datasource of an invalid source
        self.assertEqual(exsource["h:10000:1/a/b/c/attr"],
                         ["h", "10000:1", "a/b/c", "attr"])
        self.assertNotIn("a/b/attr", exsource)
        self.assertEqual(len(extangods), 6)

    def test_describer_fewer_xmls(self):
        # fewer xmls than names: each datasource fetched on its own
        class FewerServer(FakeConfigServer):
            def dataSources(self, names):
                if len(names) > 1:
                    return [self.datasources[names[-1]]]
                return FakeConfigServer.dataSources(self, names)

        res = dict((json.loads(ds)["dsname"], json.loads(ds))
                   for ds in Describer(FewerServer(
                       {"temp_ap": TEMP_AP, "sl1h": SL1H})).dataSources(
                           ["temp_ap", "sl1h"]))
        self.assertEqual(res["temp_ap"]["record"],
                         "haspp08mono:10000/p08/pilcscanslave/exp.06/adc3")
        self.assertEqual(res["sl1h"]["record"],
                         "haspp08mono:10000/p08/motor/exp.04/Position")

    def test_short_host_of_any_domain(self):
        # as before the client sources
        match = Utils.sameHost
        self.assertTrue(match("haspp08", "haspp08.desy.de"))
        self.assertTrue(match("haspp08", "haspp08.ext.desy.de"))
        self.assertFalse(match("haspp08.desy.de", "haspp08.other.org"))

    def test_default_host_alias(self):
        # TANGO_HOST with an alias of the channel host: the same address
        pool = "expchan/ctctrl/35/value"
        self.addresses.update({"tangodb": "131.169.1.2",
                               "haspp08": "131.169.1.2",
                               "haspp09": "131.169.1.3"})
        defaults = [("tangodb", 10000)]
        self.assertTrue(Utils.sourceMatch("haspp08:10000/" + pool, pool,
                                          defaults))
        self.assertFalse(Utils.sourceMatch("haspp09:10000/" + pool, pool,
                                           defaults))
        self.assertFalse(Utils.sourceMatch("haspp08:10001/" + pool, pool,
                                           defaults))

    def test_default_hosts_looked_up_once(self):
        env = dict(os.environ)
        env.pop("TANGO_HOST", None)
        with patch.dict(os.environ, env, clear=True), \
                patch.object(Utils, "_dbHosts", []), \
                patch("nxsrecconfig.Utils.defaultTangoHosts",
                      return_value=[("haspp08db", 10000)]) as dth:
            self.assertEqual(Utils.defaultHosts(), [("haspp08db", "10000")])
            self.assertEqual(Utils.defaultHosts(), [("haspp08db", "10000")])
        self.assertEqual(dth.call_count, 1)
        # a failed lookup tried again after a minute
        now = time.time()
        with patch.dict(os.environ, env, clear=True), \
                patch.object(Utils, "_dbHosts", []), \
                patch("nxsrecconfig.Utils.time.time") as tm, \
                patch("nxsrecconfig.Utils.defaultTangoHosts",
                      side_effect=[[], [("haspp08db", 10000)]]) as dth:
            tm.return_value = now
            self.assertEqual(Utils.defaultHosts(), [])
            tm.return_value = now + 30
            self.assertEqual(Utils.defaultHosts(), [])
            tm.return_value = now + 61
            self.assertEqual(Utils.defaultHosts(), [("haspp08db", "10000")])
        self.assertEqual(dth.call_count, 2)
        # not looked up for sources with hosts
        with patch.object(Utils, "defaultHosts") as dh:
            self.assertEqual(
                self.knownSources([["sl1h", "sl1h", "haspp08mono:10000/"
                                    "p08/motor/exp.04/Position"]],
                                  {"sl1h": SL1H}, defaults=None),
                {"haspp08mono:10000/p08/motor/exp.04/Position": "sl1h"})
        dh.assert_not_called()

    def test_record_and_client_of_a_datasource(self):
        # a channel with the record and one with the client source share
        # the datasource
        x = TEMP_AP.replace("name='temp_ap'", "name='x'")
        s1 = "tango://haspp08mono.desy.de:10000/expchan/" \
            "tangoattributectctrl/35/value"
        s2 = "haspp08mono:10000/p08/pilcscanslave/exp.06/adc3"
        tangods = [["a", "a", s1], ["b", "b", s2]]
        self.assertEqual(self.knownSources(tangods, {"x": x}),
                         {s1: "x", s2: "x"})

    def test_selected_before_import(self):
        # the datasources selected before the import of the measurement
        # group are preferred, also when dsg is cleared
        channel = "haspp08mono:10000/p08/motor/exp.04/Position"
        mydev = SL1H.replace("name='sl1h'", "name='mydev'")
        pm, server = self.profileManager({"mydev": mydev, "sl1h": SL1H})
        jds = pm.createDataSources([["ch", "ch", channel]],
                                   {"mydev": False, "sl1h": False},
                                   clients=False, selected=["mydev"])
        self.assertEqual(jds, {channel: "mydev"})
        jds = pm.createDataSources([["ch", "ch", channel]],
                                   {"mydev": False, "sl1h": False},
                                   clients=False)
        self.assertEqual(jds, {channel: "sl1h"})
        self.assertEqual(server.stored, [])

    def test_own_copies_of_earlier_preselections(self):
        # a <name>_<N> copy created before is reset as well
        motors = [["exp_mot05", "exp_mot05", "tango://haspp08mono.desy.de:"
                   "10000/motor/omsvme58_exp/5/Position"]]
        copy1 = SL1H.replace("name='sl1h'", "name='exp_mot05_1'").replace(
            "p08/motor/exp.04", "motor/omsvme58_exp/5")
        other = SL1H.replace("name='sl1h'", "name='exp_mot05_x'")
        pm, server = self.profileManager(
            {"exp_mot05": SL1H.replace("name='sl1h'", "name='exp_mot05'"),
             "exp_mot05_1": copy1, "exp_mot05_x": other})
        selector = pm._ProfileManager__selector
        selector["DataSourcePreselection"] = json.dumps(
            {"exp_mot05_1": False, "exp_mot05_x": False})
        pm._ProfileManager__macroServerName = "ms"
        pm._ProfileManager__syncsnapshot = False
        pm._ProfileManager__writepoolmotorpositions = True
        pm.writeallmotorpositions = True
        components = MagicMock()
        components.components.return_value = [{}]

        def describer(server, tree=False, *args):
            return components if tree else Describer(server, tree, *args)
        with patch.dict(os.environ, {"TANGO_HOST": "haspp08mono:10000"}), \
                patch.object(pm, "getPoolMotors", return_value=motors), \
                patch.object(ProfileManagerModule, "Describer",
                             side_effect=describer):
            pm._ProfileManager__addPreselectedComponents([])
        self.assertEqual(server.stored, [])
        self.assertEqual(json.loads(selector["DataSourcePreselection"]),
                         {"exp_mot05_1": None, "exp_mot05_x": False})

    def motorProfileManager(self, datasources, syncsnapshot=False):
        pm, server = self.profileManager(datasources)
        pm._ProfileManager__macroServerName = "ms"
        pm._ProfileManager__syncsnapshot = syncsnapshot
        pm._ProfileManager__writepoolmotorpositions = True
        pm.writeallmotorpositions = True
        return pm, server

    MOTORS = [["exp_mot05", "exp_mot05", "tango://haspp08mono.desy.de:"
               "10000/motor/omsvme58_exp/5/Position"]]

    def test_motor_links_after_a_changed_datasource(self):
        # a client source added to an existing datasource: found at once
        mymot5 = SL1H.replace("name='sl1h'", "name='mymot5'")
        pm, server = self.motorProfileManager({"mymot5": mymot5})
        with patch.dict(os.environ, {"TANGO_HOST": "haspp08mono:10000"}):
            self.assertEqual(pm.poolMotorDataSources(self.MOTORS),
                             ["exp_mot05"])
            server.datasources["mymot5"] = mymot5.replace(
                "</datasource>", "<client source='haspp08mono:10000/motor/"
                "omsvme58_exp/5/position'/></datasource>")
            # as each stored datasource
            server.revision += 1
            self.assertEqual(pm.poolMotorDataSources(self.MOTORS),
                             ["mymot5"])
            # unchanged: cached
            with patch.object(pm, "knownDataSources") as known:
                self.assertEqual(pm.poolMotorDataSources(self.MOTORS),
                                 ["mymot5"])
            known.assert_not_called()
            # not cached without a revision
            server.revision = "<DB_NOT_CONNECTED>"
            with patch.object(pm, "knownDataSources",
                              return_value={}) as known:
                pm.poolMotorDataSources(self.MOTORS)
                pm.poolMotorDataSources(self.MOTORS)
            self.assertEqual(known.call_count, 2)

    def test_motor_links_config_server(self):
        # the configuration server not opened before, or a new one
        mymot5 = SL1H.replace("name='sl1h'", "name='mymot5'").replace(
            "</datasource>", "<client source='haspp08mono:10000/motor/"
            "omsvme58_exp/5/position'/></datasource>")
        pm, server = self.motorProfileManager({"mymot5": mymot5})
        pm._ProfileManager__configServer = None
        with patch.dict(os.environ, {"TANGO_HOST": "haspp08mono:10000"}):
            self.assertEqual(pm.poolMotorDataSources(self.MOTORS),
                             ["mymot5"])
            pm._ProfileManager__selector["ConfigDevice"] = "other"
            self.assertEqual(
                pm.poolMotorDataSources(self.MOTORS,
                                        StoringConfigServer({})),
                ["exp_mot05"])

    def test_motor_links_failing_config_server(self):
        # the datasources cannot be read: the motor names, no exception
        pm, server = self.motorProfileManager({})
        server.availableDataSources = MagicMock(
            side_effect=RuntimeError("timeout"))
        self.assertEqual(pm.poolMotorDataSources(self.MOTORS),
                         ["exp_mot05"])

    def test_snapshot_and_motor_of_a_datasource(self):
        # the record in the snapshot and the client source of the pool
        # motor: no copy, and the link to the datasource
        sl1h = SL1H.replace(
            "</datasource>", "<client source='haspp08mono:10000/motor/"
            "omsvme58_exp/5/position'/></datasource>")
        pm, server = self.motorProfileManager({"sl1h": sl1h},
                                              syncsnapshot=True)
        pm._ProfileManager__selector.backend = MagicMock()
        pm._ProfileManager__selector.backend.getEnv.return_value = [
            ["haspp08mono:10000/p08/motor/exp.04/Position", "sl1h"]]
        self.preselect(pm, self.MOTORS)
        self.assertEqual(server.stored, [])
        with patch.dict(os.environ, {"TANGO_HOST": "haspp08mono:10000"}):
            self.assertEqual(pm.poolMotorDataSources(self.MOTORS), ["sl1h"])

    def test_found_datasource_preselected(self):
        # a found datasource of a motor without a preselection: added
        sl1h = SL1H.replace(
            "</datasource>", "<client source='haspp08mono:10000/motor/"
            "omsvme58_exp/5/position'/></datasource>")
        for before, after in (({}, {"sl1h": None}),
                              ({"sl1h": True}, {"sl1h": True}),
                              ({"sl1h": False}, {"sl1h": False})):
            with self.subTest(before=before):
                pm, server = self.motorProfileManager({"sl1h": sl1h})
                selector = pm._ProfileManager__selector
                selector["DataSourcePreselection"] = json.dumps(before)
                self.preselect(pm, self.MOTORS)
                self.assertEqual(server.stored, [])
                self.assertEqual(
                    json.loads(selector["DataSourcePreselection"]), after)

    def test_short_records_of_other_datasources(self):
        # a CLIENT datasource with the short host, or without the host for
        # a channel with the short one, as before the client sources
        rest = "expchan/ctctrl/35/value"
        for record, channel, expected in (
                ("haspp08:10000/", "tango://haspp08.desy.de:10000/", "c1"),
                ("", "tango://haspp08:10000/", "c1"),
                ("", "tango://haspp08.desy.de:10000/", None),
                ("haspp08:10000/", "tango://haspp08.desy.de:10001/", None)):
            with self.subTest(record=record, channel=channel):
                client = ("<definition><datasource type='CLIENT' name='c1'>"
                          "<record name='%s%s'/></datasource></definition>"
                          % (record, rest))
                self.assertEqual(
                    self.knownSources([["c1", "c1", channel + rest]],
                                      {"c1": client}).get(channel + rest),
                    expected)

    def test_create_requested_name(self):
        # CreateDataSources: the requested name, not a datasource with the
        # source as its client
        settings = Settings.__new__(Settings)
        pm, server = self.profileManager({"temp_ap": TEMP_AP})
        settings._Settings__profileManager = pm
        with patch.dict(os.environ, {"TANGO_HOST": "haspp08mono:10000"}):
            settings.createDataSources(json.dumps({"mytemp": self.CHANNEL}))
        self.assertEqual(server.stored, ["mytemp"])

    def test_motor_links_without_macro_server(self):
        # the macro server not available: the given motors
        sl1h = SL1H.replace(
            "<record name='Position'/>",
            "<record name='Position'/><client "
            "source='haspp08mono:10000/motor/omsvme58_exp/5/position'/>")
        pm, _ = self.motorProfileManager({"sl1h": sl1h}, syncsnapshot=True)
        selector = pm._ProfileManager__selector
        selector.backend = MagicMock()
        selector.backend.getEnv.side_effect = RuntimeError("no macro server")
        with patch.dict(os.environ, {"TANGO_HOST": "haspp08mono:10000"}), \
                patch.object(pm, "getPoolMotors",
                             side_effect=RuntimeError("no pool")):
            self.assertEqual(pm.poolMotorDataSources(self.MOTORS), ["sl1h"])

    def test_user_copy_name_not_reset(self):
        # a datasource of the user with a <name>_<N> name and a client
        # source: its preselection is kept
        user = SL1H.replace("name='sl1h'", "name='exp_mot05_2'").replace(
            "</datasource>", "<client source='haspp08mono:10000/motor/"
            "omsvme58_exp/5/position'/></datasource>")
        pm, server = self.motorProfileManager({"exp_mot05_2": user})
        selector = pm._ProfileManager__selector
        selector["DataSourcePreselection"] = json.dumps(
            {"exp_mot05_2": True})
        components = MagicMock()
        components.components.return_value = [{}]

        def describer(server, tree=False, *args):
            return components if tree else Describer(server, tree, *args)
        with patch.dict(os.environ, {"TANGO_HOST": "haspp08mono:10000"}), \
                patch.object(pm, "getPoolMotors", return_value=self.MOTORS), \
                patch.object(ProfileManagerModule, "Describer",
                             side_effect=describer):
            pm._ProfileManager__addPreselectedComponents([])
        self.assertEqual(server.stored, [])
        self.assertEqual(json.loads(selector["DataSourcePreselection"]),
                         {"exp_mot05_2": True})

    def test_address_lookup(self):
        self.addressPatcher.stop()
        now = time.time()
        with patch.object(Utils, "_addresses", {}), \
                patch("nxsrecconfig.Utils.time.time") as tm, \
                patch("nxsrecconfig.Utils.socket.gethostbyname",
                      side_effect=[OSError("no dns"), "131.169.1.2"]) as gh:
            # a failed lookup tried again after a minute
            tm.return_value = now
            self.assertIsNone(Utils.hostAddress("tangodb"))
            tm.return_value = now + 30
            self.assertIsNone(Utils.hostAddress("tangodb"))
            tm.return_value = now + 61
            self.assertEqual(Utils.hostAddress("tangodb"), "131.169.1.2")
            tm.return_value = now + 3000
            self.assertEqual(Utils.hostAddress("tangodb"), "131.169.1.2")
            self.assertEqual(gh.call_count, 2)
            # again after an hour: the previous address after a failure,
            # then the address of the moved alias
            gh.side_effect = [OSError("no dns"), "131.169.1.9"]
            tm.return_value = now + 4000
            self.assertEqual(Utils.hostAddress("tangodb"), "131.169.1.2")
            tm.return_value = now + 4061
            self.assertEqual(Utils.hostAddress("tangodb"), "131.169.1.9")
        self.assertEqual(gh.call_count, 4)

        # a slow name service: the timeout
        def slow(host):
            time.sleep(1.0)
            return "131.169.1.3"
        with patch.object(Utils, "_addresses", {}), \
                patch.object(Utils, "ADDRESS_TIMEOUT", 0.05), \
                patch("nxsrecconfig.Utils.socket.gethostbyname",
                      side_effect=slow):
            start = time.time()
            self.assertIsNone(Utils.hostAddress("slowhost"))
            self.assertLess(time.time() - start, 0.5)

    def test_alias_with_hosts(self):
        # both sources with hosts: an alias of the same address
        source = "p08/motor/exp.04/Position"
        self.addresses.update({"tangodb": "131.169.1.2",
                               "haspp08.desy.de": "131.169.1.2",
                               "haspp09": "131.169.1.3"})
        self.assertTrue(Utils.sourceMatch(
            "tangodb:10000/" + source,
            "tango://haspp08.desy.de:10000/" + source))
        self.assertFalse(Utils.sourceMatch(
            "haspp09:10000/" + source, "tangodb:10000/" + source))
        self.assertFalse(Utils.sourceMatch(
            "tangodb:10001/" + source,
            "tango://haspp08.desy.de:10000/" + source))

    def test_datasource_of_the_name(self):
        # not a copy or another datasource with the same record
        own = SL1H.replace("name='sl1h'", "name='exp_mot05'").replace(
            "p08/motor/exp.04", "motor/omsvme58_exp/5")
        for other in ("exp_mot05_1", "z"):
            with self.subTest(other=other):
                pm, server = self.motorProfileManager(
                    {"exp_mot05": own,
                     other: own.replace("'exp_mot05'", "'%s'" % other)})
                self.preselect(pm, self.MOTORS)
                self.assertEqual(json.loads(
                    pm._ProfileManager__selector[
                        "DataSourcePreselection"]), {"exp_mot05": None})
                self.assertEqual(pm.poolMotorDataSources(self.MOTORS),
                                 ["exp_mot05"])
                self.assertEqual(server.stored, [])

    def test_local_host(self):
        # localhost of TANGO_HOST and the name of the host in the pool
        source = "a/b/c/Value"
        default = [("localhost", 10000)]
        self.addresses.update({"mypc": "127.0.1.1", "other": "131.169.1.2"})
        with patch("nxsrecconfig.Utils.socket.gethostname",
                   return_value="thispc"):
            for host, same in (("mypc", True), ("thispc.desy.de", True),
                               ("127.0.0.1", True), ("other", False)):
                with self.subTest(host=host):
                    self.assertEqual(Utils.sourceMatch(
                        "tango://%s:10000/%s" % (host, source), source,
                        default), same)
                    self.assertEqual(Utils.sourceMatch(
                        "%s:10000/%s" % (host, source),
                        "localhost:10000/" + source), same)

    def test_links_after_failed_description(self):
        # the datasource cannot be described for a short time
        sl1h = SL1H.replace(
            "</datasource>", "<client source='haspp08mono:10000/motor/"
            "omsvme58_exp/5/position'/></datasource>")
        pm, server = self.motorProfileManager({"sl1h": sl1h})
        now = time.time()
        with patch.dict(os.environ, {"TANGO_HOST": "haspp08mono:10000"}), \
                patch.object(Utils, "_addresses", {}), \
                patch.object(Utils, "_dbHosts", []), \
                patch("nxsrecconfig.ProfileManager.time.time") as tm:
            tm.return_value = now
            with patch.object(server, "dataSources",
                              side_effect=RuntimeError("timeout")):
                self.assertEqual(pm.poolMotorDataSources(self.MOTORS),
                                 ["exp_mot05"])
            tm.return_value = now + 61
            self.assertEqual(pm.poolMotorDataSources(self.MOTORS), ["sl1h"])
            self.assertIsNone(pm._ProfileManager__poolMotorCache[2])

    def test_describer_nested_datasource(self):
        calc = ("<definition><datasource type='PYEVAL' name='calc'>%s"
                "<result>ds.result = 1</result></datasource></definition>"
                % TEMP_AP.split("<definition>")[1].split("</definition>")[0])
        ds, = Describer(FakeConfigServer({"calc": calc})).dataSources(
            ["calc"])
        js = json.loads(ds)
        self.assertEqual((js["dsname"], js["dstype"]), ("calc", "PYEVAL"))
        self.assertNotIn("clients", js)

    def test_channel_without_tango_attribute(self):
        # no null in the selection
        pm, _ = self.profileManager({})
        dsg, hel = {}, set()
        conf = {"controllers": {"__tango__": {"channels": {
            "x": {"name": "x", "source": "a/b/attr", "plot_type": 0}}}}}
        with patch.object(ProfileManagerModule.logger, "warning") as warning:
            pm._ProfileManager__readTangoChannels(
                conf, [["x", "x", "a/b/attr"]], dsg, hel, {}, {})
        self.assertEqual((dsg, hel), ({}, set()))
        warning.assert_called_once()

    def test_create_existing_record(self):
        # an existing datasource with the record: reported
        settings = Settings.__new__(Settings)
        settings._streams = MagicMock()
        pm, server = self.profileManager({"sl1h": SL1H})
        settings._Settings__profileManager = pm
        settings.createDataSources(json.dumps(
            {"mymot": "haspp08mono:10000/p08/motor/exp.04/position"}))
        self.assertEqual(server.stored, [])
        self.assertIn("mymot is not created",
                      settings._streams.warn.call_args[0][0])


if __name__ == '__main__':
    unittest.main()
