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
# \file SettingsModes_test.py
# unittests for the CreateDataSources command, the SyncSnapshot and
# WritePoolMotorPositions modes and the configuration server module mode
#
import unittest
import os
import sys
import json
import lxml.etree

try:
    import tango
except Exception:
    import PyTango as tango

from nxsrecconfig.Settings import Settings
from nxsrecconfig.Utils import MSUtils

try:
    import Settings_test
except Exception:
    from . import Settings_test


def dsrecord(xml):
    """ provides the parameters of a TANGO datasource xml

    :returns: (datasource name, device, record, hostname, port, group)
    """
    root = lxml.etree.fromstring(xml.encode())
    ds = root if root.tag == "datasource" else root.find(".//datasource")
    dv = ds.find("device")
    return (ds.get("name"), dv.get("name"), ds.find("record").get("name"),
            dv.get("hostname"), dv.get("port"), dv.get("group"))


class SettingsModesTest(Settings_test.SettingsTest):

    def __init__(self, methodName):
        Settings_test.SettingsTest.__init__(self, methodName)
        db = tango.Database()
        #: (:obj:`str`) tango host
        self._host = db.get_db_host()
        #: (:obj:`str`) tango port
        self._port = str(db.get_db_port())
        #: (:obj:`str`) door name
        self._door = 'doortestp09/testts/t1r228'
        #: (:obj:`str`) test server device
        self._device = self._simps.new_device_info_writer.name

    def openSettings(self, **props):
        """ opens recorder settings connected to the test servers

        :param props: NXSRecSelector properties, i.e. SyncSnapshot,
                      WritePoolMotorPositions, CheckDescription,
                      MutedMotorFilters, DefaultPreselectedComponents
        :returns: settings
        :rtype: :class:`nxsrecconfig.Settings.Settings`
        """
        db = tango.Database()
        msname = list(self._ms.ms.keys())[0]
        db.put_device_property(
            msname, {'PoolNames': self._pool.dp.name()})
        self._ms.dps[msname].Init()
        rs = self.newSettings(props)
        rs.configDevice = self._cf.dp.name()
        rs.door = self._door
        rs.mntGrp = "nxsmntgrp"
        return rs

    def newSettings(self, props):
        """ creates recorder settings with the given properties

        :param props: NXSRecSelector properties
        :returns: settings
        :rtype: :class:`nxsrecconfig.Settings.Settings`
        """
        rs = Settings(
            syncsnapshot=props.get("SyncSnapshot", False),
            writepoolmotorpositions=props.get(
                "WritePoolMotorPositions", False),
            checkdescription=props.get("CheckDescription", True))
        rs.masterTimer = True
        rs.masterTimerFirst = False
        if "MutedMotorFilters" in props:
            rs.mutedMotorFilters = props["MutedMotorFilters"]
        if "DefaultPreselectedComponents" in props:
            rs.defaultPreselectedComponents = \
                props["DefaultPreselectedComponents"]
        if "ValueRefVDS" in props:
            rs.valueRefVDS = props["ValueRefVDS"]
        if "SyncPoolDataSources" in props:
            rs.syncPoolDataSources = props["SyncPoolDataSources"]
        return rs

    def source(self, attr, device=None, host=None):
        """ provides a full tango source

        :param attr: attribute name
        :param device: device name
        :param host: tango host
        :returns: tango source with host and port
        """
        return "%s:%s/%s/%s" % (host or self._host, self._port,
                                device or self._device, attr)

    def storedDataSources(self):
        """ provides datasources stored in the configuration server

        :returns: dictionary with datasource xmls
        """
        return json.loads(self._cf.dp.GetCommandVariable("DSDICT"))

    # CreateDataSources command, #8
    def test_createDataSources(self):
        fun = sys._getframe().f_code.co_name
        print("Run: %s.%s() " % (self.__class__.__name__, fun))

        rs = self.openSettings()
        existing = {
            "myscalar": (
                '<definition><datasource type="TANGO" name="myscalar">'
                '<record name="ScalarLong"/>'
                '<device member="attribute" name="%s"/>'
                '</datasource></definition>' % self._device),
        }
        self._cf.dp.SetCommandVariable(["DSDICT", json.dumps(existing)])

        rs.createDataSources(json.dumps({
            # new datasource
            "mydouble": self.source("ScalarDouble"),
            # name of an existing datasource with other source
            "myscalar": self.source("ScalarFloat"),
            # with tango:// prefix
            "mylong": "tango://" + self.source("ScalarULong"),
            # source of an existing datasource without tango host
            "mylong2": self.source("ScalarLong"),
        }))
        dss = self.storedDataSources()
        self.assertEqual(
            sorted(dss.keys()),
            ["mydouble", "mylong", "myscalar", "myscalar_1"])
        self.assertEqual(dss["myscalar"], existing["myscalar"])
        self.assertEqual(
            dsrecord(dss["mydouble"]),
            ("mydouble", self._device, "ScalarDouble", self._host,
             self._port, "__CLIENT__"))
        self.assertEqual(
            dsrecord(dss["myscalar_1"]),
            ("myscalar_1", self._device, "ScalarFloat", self._host,
             self._port, "__CLIENT__"))
        self.assertEqual(
            dsrecord(dss["mylong"]),
            ("mylong", self._device, "ScalarULong", self._host,
             self._port, "__CLIENT__"))

        # known sources are not created again
        rs.createDataSources(json.dumps({
            "otherdouble": self.source("ScalarDouble"),
            "otherfloat": "tango://" + self.source("ScalarFloat"),
        }))
        self.assertEqual(
            sorted(self.storedDataSources().keys()),
            ["mydouble", "mylong", "myscalar", "myscalar_1"])

        # sources with a full host name match records with its short name
        fqdn = "%s.example.com" % self._host.split(".")[0]
        rs.createDataSources(json.dumps({
            "fqdnlong": "%s:%s/%s/ScalarULong" % (
                fqdn, self._port, self._device),
        }))
        dss = self.storedDataSources()
        if self._host == self._host.split(".")[0]:
            self.assertEqual(
                sorted(dss.keys()),
                ["mydouble", "mylong", "myscalar", "myscalar_1"])
        else:
            self.assertEqual(
                sorted(dss.keys()),
                ["fqdnlong", "mydouble", "mylong", "myscalar",
                 "myscalar_1"])
            self.assertEqual(
                dsrecord(dss["fqdnlong"]),
                ("fqdnlong", self._device, "ScalarULong", fqdn,
                 self._port, "__CLIENT__"))

        # sources of the default tango host
        rs.createDataSources(json.dumps({
            "myshort": "%s/ScalarShort" % self._device,
            "myalias": "myalias/ScalarShort",
        }))
        dss2 = self.storedDataSources()
        self.assertEqual(
            sorted(dss2.keys()),
            sorted(list(dss.keys()) + ["myalias", "myshort"]))
        self.assertEqual(
            dsrecord(dss2["myshort"]),
            ("myshort", self._device, "ScalarShort", None, None,
             "__CLIENT__"))
        self.assertEqual(
            dsrecord(dss2["myalias"]),
            ("myalias", "myalias", "ScalarShort", None, None,
             "__CLIENT__"))
        dss = dss2

        # wrong sources are reported, the other datasources are created
        with self.assertRaises(Exception) as cm:
            rs.createDataSources(json.dumps({
                "mybool": "%s/ScalarBoolean" % self._device,
                "mybad": "ScalarBoolean",
                "mybad2": "ttestp09/testts/ScalarBoolean",
            }))
        self.assertTrue("mybad: ScalarBoolean" in str(cm.exception))
        self.assertTrue(
            "mybad2: ttestp09/testts/ScalarBoolean" in str(cm.exception))
        self.assertTrue("mybool" not in str(cm.exception))
        dss2 = self.storedDataSources()
        self.assertEqual(
            sorted(dss2.keys()), sorted(list(dss.keys()) + ["mybool"]))
        dss = dss2

        # empty arguments
        rs.createDataSources("{}")
        rs.createDataSources("")
        self.assertEqual(
            sorted(self.storedDataSources().keys()),
            sorted(dss.keys()))

        # name and source pairs, sources with tango host and port
        rs.createDataSources("myplain %s, myplain2;tango://%s" % (
            self.source("ScalarUShort"), self.source("ScalarUChar")))
        dss2 = self.storedDataSources()
        self.assertEqual(
            sorted(dss2.keys()),
            sorted(list(dss.keys()) + ["myplain", "myplain2"]))
        self.assertEqual(
            dsrecord(dss2["myplain"]),
            ("myplain", self._device, "ScalarUShort", self._host,
             self._port, "__CLIENT__"))
        self.assertEqual(
            dsrecord(dss2["myplain2"]),
            ("myplain2", self._device, "ScalarUChar", self._host,
             self._port, "__CLIENT__"))

        # odd number of items
        self.assertRaises(
            Exception, rs.createDataSources,
            "myodd %s myodd2" % self.source("ScalarString"))
        self.assertEqual(
            sorted(self.storedDataSources().keys()), sorted(dss2.keys()))

    def tangoDataSource(self, name, attr, host=True):
        """ provides xml of a TANGO datasource of the test server

        :param name: datasource name
        :param attr: attribute name
        :param host: with tango host
        :returns: datasource xml
        """
        hst = ' hostname="%s" port="%s"' % (self._host, self._port) \
            if host else ""
        return (
            '<definition><datasource type="TANGO" name="%s">'
            '<record name="%s"/>'
            '<device member="attribute" name="%s"%s/>'
            '</datasource></definition>' % (name, attr, self._device, hst))

    @classmethod
    def component(cls, fields):
        """ provides xml of a component

        :param fields: list of (datasource name, strategy)
        :returns: component xml
        """
        return (
            '<definition><group type="NXcollection" name="snapshot">%s'
            '</group></definition>' % "".join(
                '<field name="%s">$datasources.%s<strategy mode="%s"/>'
                '</field>' % (ds, ds, st) for ds, st in fields))

    def setSnapshotServer(self):
        """ sets components and datasources of the configuration server
        """
        self._cf.dp.SetCommandVariable(["CPDICT", json.dumps({
            # all its datasources are in the snapshot
            "snapcp": self.component(
                [("snap_double", "INIT"), ("snap_long", "FINAL")]),
            # some its datasources are in the snapshot
            "halfcp": self.component(
                [("snap_float", "INIT"), ("other_short", "INIT")]),
            # only STEP datasources
            "stepcp": self.component([("snap_ulong", "STEP")]),
        })])
        self._cf.dp.SetCommandVariable(["DSDICT", json.dumps({
            "snap_double": self.tangoDataSource(
                "snap_double", "ScalarDouble"),
            "snap_long": self.tangoDataSource("snap_long", "ScalarLong"),
            "snap_float": self.tangoDataSource("snap_float", "ScalarFloat"),
            "snap_ulong": self.tangoDataSource("snap_ulong", "ScalarULong"),
            "other_short": self.tangoDataSource(
                "other_short", "ScalarShort"),
        })])

    def setPreScanSnapshot(self):
        """ sets PreScanSnapshot of the macro server
        """
        MSUtils.setEnv(
            'PreScanSnapshot',
            [(self.source("ScalarDouble"), "snap_double"),
             (self.source("ScalarLong"), "snap_long"),
             (self.source("ScalarFloat"), "snap_float"),
             (self.source("ScalarULong"), "snap_ulong"),
             (self.source("ScalarUShort"), "snap_new")],
            list(self._ms.ms.keys())[0])

    # SyncSnapshot mode, #7
    def test_syncSnapshot(self):
        fun = sys._getframe().f_code.co_name
        print("Run: %s.%s() " % (self.__class__.__name__, fun))

        for sync in [False, True]:
            self._cf.dp.SetCommandVariable(["SELDICT", json.dumps({})])
            self.setSnapshotServer()
            rs = self.openSettings(
                SyncSnapshot=sync, CheckDescription=False,
                DefaultPreselectedComponents=["halfcp"])
            self.setPreScanSnapshot()
            conf = json.loads(rs.profileConfiguration)
            conf["ComponentPreselection"] = json.dumps(
                {"snapcp": False, "stepcp": False})
            conf["DataSourcePreselection"] = json.dumps({"other": True})
            rs.profileConfiguration = json.dumps(conf)
            rs.storeProfile()

            rs.syncProfile()

            cps = json.loads(self.value(rs, "ComponentPreselection"))
            dss = json.loads(self.value(rs, "DataSourcePreselection"))
            stored = self.storedDataSources()
            if not sync:
                self.assertEqual(
                    cps, {"snapcp": False, "stepcp": False})
                self.assertEqual(dss, {"other": True})
                self.assertTrue("snap_new" not in stored)
                continue

            # snapcp is replaced by its snapshot datasources
            self.assertEqual(
                cps, {"snapcp": None, "stepcp": False, "halfcp": False})
            # the remaining snapshot datasources are preselected
            self.assertEqual(
                dss, {"other": True, "snap_float": None,
                      "snap_ulong": None, "snap_new": None})
            # datasources are created only for unknown sources
            self.assertEqual(
                sorted(stored.keys()),
                ["other_short", "snap_double", "snap_float", "snap_long",
                 "snap_new", "snap_ulong"])
            self.assertEqual(
                dsrecord(stored["snap_new"]),
                ("snap_new", self._device, "ScalarUShort", self._host,
                 self._port, "__CLIENT__"))

            # the synchronized preselection is stored
            stored = json.loads(json.loads(
                self._cf.dp.GetCommandVariable("SELDICT"))["nxsmntgrp"])
            self.assertEqual(
                json.loads(stored["ComponentPreselection"]), cps)
            self.assertEqual(
                json.loads(stored["DataSourcePreselection"]), dss)

            # the stored preselection is kept without the snapshot
            MSUtils.setEnv(
                'PreScanSnapshot', [], list(self._ms.ms.keys())[0])
            rs.syncProfile()
            self.assertEqual(
                json.loads(self.value(rs, "ComponentPreselection")), cps)
            self.assertEqual(
                json.loads(self.value(rs, "DataSourcePreselection")), dss)

    # WritePoolMotorPositions mode, #76
    def test_writePoolMotorPositions(self):
        fun = sys._getframe().f_code.co_name
        print("Run: %s.%s() " % (self.__class__.__name__, fun))

        hostport = "%s:%s" % (self._host, self._port)
        motors = [
            # motor with tango host, a datasource is created
            {"name": "mot01", "full_name": "tango://%s/motor/ctrl/1"
             % hostport},
            # motor without tango host, of the default tango host
            {"name": "mot02", "full_name": "motor/ctrl/2/Position"},
            # motor with an existing datasource used by a component
            {"name": "mot03", "full_name": "%s/motor/ctrl/3" % hostport},
            # muted motor
            {"name": "muted01", "full_name": "%s/motor/ctrl/4" % hostport},
        ]
        for write in [False, True]:
            self._cf.dp.SetCommandVariable(["SELDICT", json.dumps({})])
            self._cf.dp.SetCommandVariable(["CPDICT", json.dumps({
                "motcp": self.component([("mot03", "INIT")]),
            })])
            self._cf.dp.SetCommandVariable(["DSDICT", json.dumps({
                "mot03": (
                    '<definition><datasource type="TANGO" name="mot03">'
                    '<record name="position"/>'
                    '<device member="attribute" name="motor/ctrl/3"'
                    ' hostname="%s" port="%s"/>'
                    '</datasource></definition>' % (self._host, self._port)),
            })])
            self._pool.dp.MotorList = [json.dumps(mt) for mt in motors]
            rs = self.openSettings(
                WritePoolMotorPositions=write, CheckDescription=False,
                MutedMotorFilters=["muted*"])
            conf = json.loads(rs.profileConfiguration)
            conf["ComponentPreselection"] = json.dumps({"motcp": False})
            conf["DataSourcePreselection"] = json.dumps({})
            rs.profileConfiguration = json.dumps(conf)

            rs.syncProfile()

            cps = json.loads(self.value(rs, "ComponentPreselection"))
            dss = json.loads(self.value(rs, "DataSourcePreselection"))
            stored = self.storedDataSources()
            if not write:
                self.assertEqual(cps, {"motcp": False})
                self.assertEqual(dss, {})
                self.assertEqual(sorted(stored.keys()), ["mot03"])
                continue

            # the component of the motor position is preselected
            self.assertEqual(cps, {"motcp": None})
            # all not muted motors are preselected
            self.assertEqual(
                dss, {"mot01": None, "mot02": None, "mot03": None})
            self.assertEqual(
                sorted(stored.keys()), ["mot01", "mot02", "mot03"])
            # datasource of the default tango host
            self.assertEqual(
                dsrecord(stored["mot02"]),
                ("mot02", "motor/ctrl/2", "Position", None, None,
                 "__CLIENT__"))
            self.assertEqual(
                dsrecord(stored["mot01"]),
                ("mot01", "motor/ctrl/1", "position", self._host,
                 self._port, "__CLIENT__"))

    # ValueRefVDS property, #144
    def test_valueRefVDS(self):
        fun = sys._getframe().f_code.co_name
        print("Run: %s.%s() " % (self.__class__.__name__, fun))

        from nxsrecconfig.WriterConfiguration import WriterConfiguration
        for props, value in [({}, True),
                             ({"ValueRefVDS": False}, False),
                             ({"ValueRefVDS": True}, True)]:
            rs = self.openSettings(**props)
            self.assertEqual(bool(rs.valueRefVDS), value)
            # the default of channels without the value_ref_vds property
            wc = WriterConfiguration(rs, {"ChannelProperties": json.dumps(
                {"value_ref_vds": {"other": not value}})})
            self.assertEqual(
                wc._WriterConfiguration__valueRefVDS("image"), value)
            wc = WriterConfiguration(rs, {"ChannelProperties": json.dumps(
                {"value_ref_vds": {"image": not value}})})
            self.assertEqual(
                wc._WriterConfiguration__valueRefVDS("image"), not value)

    @classmethod
    def poolChannel(cls, name, ctrl, interfaces, ctype):
        """ provides a pool channel description

        :param name: channel alias
        :param ctrl: controller name
        :param interfaces: channel interfaces
        :param ctype: channel type
        :returns: JSON channel description
        """
        return json.dumps({
            "name": name, "type": ctype, "interfaces": interfaces,
            "full_name": "tango://haso:10000/expchan/%s/1" % ctrl,
            "source": "haso:10000/expchan/%s/1/value" % ctrl,
            "controller": ctrl})

    def setPoolElements(self, names):
        """ sets elements of the test pool

        :param names: element names, i.e. ct01, ct02, mca01 and mot01
        """
        channels = {
            "ct01": self.poolChannel(
                "ct01", "ctctrl01", ["CTExpChannel"], "CTExpChannel"),
            "ct02": self.poolChannel(
                "ct02", "ctctrl02", ["CTExpChannel"], "CTExpChannel"),
            "mca01": self.poolChannel(
                "mca01", "mcactrl01", ["OneDExpChannel"],
                "OneDExpChannel"),
        }
        chs = [channels[nm] for nm in ["ct01", "ct02", "mca01"]
               if nm in names]
        self._pool.dp.AcqChannelList = chs
        self._pool.dp.ExpChannelList = chs
        self._pool.dp.MotorList = [json.dumps({
            "name": "mot01", "type": "Motor",
            "full_name": "tango://haso:10000/motor/motctrl01/1"})] \
            if "mot01" in names else []

    # SyncPoolDataSources property, #192
    def test_syncPoolDataSources(self):
        fun = sys._getframe().f_code.co_name
        print("Run: %s.%s() " % (self.__class__.__name__, fun))

        def selection(rs, store=True):
            stored = json.loads(json.loads(
                self._cf.dp.GetCommandVariable("SELDICT"))["nxsmntgrp"])
            values = dict((var, json.loads(self.value(rs, var)))
                          for var in [
                              "DataSourceSelection",
                              "DataSourcePreselection",
                              "OrderedChannels", "Timer",
                              "UnplottedComponents", "ChannelProperties"])
            for var, value in values.items():
                # the profile is stored
                if store:
                    self.assertEqual(json.loads(stored[var]), value, var)
            return values

        for sync in [True, False]:
            self._cf.dp.SetCommandVariable(["SELDICT", json.dumps({})])
            # a datasource of the configuration server
            self._cf.dp.SetCommandVariable(["DSDICT", json.dumps({
                "cfgds": self.tangoDataSource("cfgds", "ScalarDouble")})])
            self.setPoolElements(["ct01", "ct02", "mca01", "mot01"])
            rs = self.openSettings(
                SyncPoolDataSources=sync, CheckDescription=False)
            self.assertEqual(bool(rs.syncPoolDataSources), sync)
            conf = json.loads(rs.profileConfiguration)
            conf["DataSourceSelection"] = json.dumps(
                {"ct01": True, "ct02": False, "mca01": True,
                 "cfgds": True})
            conf["DataSourcePreselection"] = json.dumps({"mot01": True})
            conf["OrderedChannels"] = json.dumps(["ct01", "mca01", "ct02"])
            conf["Timer"] = json.dumps(["ct01"])
            conf["UnplottedComponents"] = json.dumps(["mca01"])
            conf["ChannelProperties"] = json.dumps({
                "label": {"mca01": "mca", "cfgds": "cfg"},
                "nexus_path": {"ct01": "/entry/ct01"},
                "__triggergatedict__": {"ct01": "x"}})
            rs.profileConfiguration = json.dumps(conf)

            # pool elements of the profile are recorded
            rs.fetchProfile()
            values = selection(rs)
            props = values["ChannelProperties"]
            if sync:
                self.assertEqual(props["__poolelements__"],
                                 ["ct01", "ct02", "mca01", "mot01"])
            else:
                self.assertTrue("__poolelements__" not in props)
            self.assertEqual(values["Timer"], ["ct01"])

            # elements removed from the pool
            self.setPoolElements(["ct02", "mot01"])
            rs.fetchProfile()
            values = selection(rs, sync)
            props = values["ChannelProperties"]
            if not sync:
                # the selection and ordered channels follow the pool
                # channels without SyncPoolDataSources, other settings not
                self.assertEqual(values["DataSourceSelection"],
                                 {"ct02": False, "cfgds": True})
                self.assertEqual(values["OrderedChannels"], ["ct02"])
                self.assertEqual(values["Timer"], ["ct01"])
                self.assertEqual(values["UnplottedComponents"], ["mca01"])
                self.assertEqual(props["label"],
                                 {"mca01": "mca", "cfgds": "cfg"})
                self.assertEqual(props["nexus_path"], {"ct01": "/entry/ct01"})
                continue
            # other datasources are kept
            self.assertEqual(values["DataSourceSelection"],
                             {"ct02": False, "cfgds": True})
            self.assertEqual(values["DataSourcePreselection"],
                             {"mot01": True})
            self.assertEqual(values["OrderedChannels"], ["ct02"])
            self.assertEqual(values["UnplottedComponents"], [])
            # the first available timer
            self.assertEqual(values["Timer"], ["ct02"])
            self.assertEqual(props["label"], {"cfgds": "cfg"})
            self.assertEqual(props["nexus_path"], {})
            # special channel properties are not changed
            self.assertEqual(props["__triggergatedict__"], {"ct01": "x"})
            self.assertEqual(props["__poolelements__"], ["ct02", "mot01"])

            # without available timers
            self.setPoolElements(["mca01", "mot01"])
            rs.fetchProfile()
            values = selection(rs)
            self.assertEqual(values["Timer"], [])
            # available pool channels are listed as not selected
            self.assertEqual(values["DataSourceSelection"],
                             {"cfgds": True, "mca01": False})
            self.assertEqual(
                values["ChannelProperties"]["__poolelements__"],
                ["mca01", "mot01"])

            # settings of elements back in the pool are not restored
            self.setPoolElements(["ct01", "ct02", "mca01", "mot01"])
            rs.fetchProfile()
            values = selection(rs)
            self.assertFalse(any(values["DataSourceSelection"].get(nm)
                                 for nm in ["ct01", "ct02", "mca01"]))
            self.assertEqual(values["Timer"], [])
            self.assertEqual(values["ChannelProperties"]["label"],
                             {"cfgds": "cfg"})

    @classmethod
    def openConfigModule(cls):
        """ opens the configuration server module with the default database

        :returns: configuration server module or None
        """
        try:
            from nxsconfigserver import XMLConfigurator
            xmlc = XMLConfigurator.XMLConfigurator()
            xmlc.jsonsettings = json.dumps({
                "db": "nxsconfig", "use_unicode": True,
                "read_default_file": "%s/.my.cnf" % os.path.expanduser("~")})
            xmlc.open()
            xmlc.availableComponents()
            return xmlc
        except Exception as e:
            print("NXSConfigServer module not available: %s" % e)
            return None

    # configuration server module mode, #2
    def test_configserver_module(self):
        fun = sys._getframe().f_code.co_name
        print("Run: %s.%s() " % (self.__class__.__name__, fun))

        xmlc = self.openConfigModule()
        if xmlc is None:
            self.skipTest("NXSConfigServer database is not available")

        suffix = "%08x" % self._rnd.getrandbits(32)
        cpname = "nxsrsmodcp_%s" % suffix
        dsname = "nxsrsmodds_%s" % suffix
        newds = "nxsrsmodnew_%s" % suffix
        mgname = "nxsrsmodmg_%s" % suffix
        dcpname = None
        rs = None
        try:
            xmlc.xmlstring = self.tangoDataSource(dsname, "ScalarDouble")
            xmlc.storeDataSource(dsname)
            xmlc.xmlstring = (
                '<definition><group type="NXentry" name="entry">'
                '<group type="NXinstrument" name="instrument">'
                '<field name="double" type="NX_FLOAT64">'
                '$datasources.%s<strategy mode="INIT"/></field>'
                '</group></group></definition>' % dsname)
            xmlc.storeComponent(cpname)

            rs = self.openSettings(CheckDescription=False)
            rs.configDevice = "module"
            rs.mntGrp = mgname
            self.assertEqual(rs.configDevice, "module")

            # configuration server commands
            self.assertTrue(cpname in rs.availableComponents())
            self.assertTrue(dsname in rs.availableDataSources())
            self.assertEqual(
                sorted(rs.mandatoryComponents()),
                sorted(xmlc.mandatoryComponents()))
            desc = json.loads(rs.dataSourceDescription([dsname])[0])
            self.assertEqual(desc["dsname"], dsname)
            self.assertEqual(desc["dstype"], "TANGO")
            self.assertEqual(
                desc["record"], self.source("ScalarDouble"))

            # profiles stored in the database
            conf = json.loads(rs.profileConfiguration)
            conf["ComponentSelection"] = json.dumps({cpname: True})
            rs.profileConfiguration = json.dumps(conf)
            self.assertTrue(mgname in rs.availableProfiles())
            self.assertTrue(mgname in xmlc.availableSelections())
            stored = json.loads(xmlc.selections([mgname])[0])
            self.assertEqual(
                json.loads(stored["ComponentSelection"]), {cpname: True})
            self.assertEqual(rs.selectedComponents(), [cpname])
            sources = json.loads(rs.componentSources([cpname]))
            self.assertEqual(
                [sr["dsname"] for sr in sources], [dsname])

            # datasources created in the database
            rs.createDataSources(json.dumps(
                {newds: self.source("ScalarLong")}))
            self.assertTrue(newds in xmlc.availableDataSources())
            self.assertEqual(
                dsrecord(xmlc.dataSources([newds])[0]),
                (newds, self._device, "ScalarLong", self._host,
                 self._port, "__CLIENT__"))

            # dynamic components stored in the database
            dcpname = rs.createDynamicComponent(
                [json.dumps([newds]), "", "[]"])
            self.assertTrue(dcpname in xmlc.availableComponents())
            dcp = xmlc.components([dcpname])[0]
            self.assertTrue("$datasources.%s" % newds in dcp
                            or 'name="%s"' % newds in dcp)

            # writer configuration
            xml = rs.createWriterConfiguration([cpname, dcpname])
            root = lxml.etree.fromstring(xml.encode())
            fields = [fd.get("name") for fd in root.iter("field")]
            self.assertTrue("double" in fields)
            self.assertTrue(newds in fields)
            rs.removeDynamicComponent(dcpname)
            self.assertTrue(dcpname not in xmlc.availableComponents())
            dcpname = None

            rs.deleteProfile(mgname)
            self.assertTrue(mgname not in xmlc.availableSelections())
        finally:
            if dcpname and dcpname in xmlc.availableComponents():
                xmlc.deleteComponent(dcpname)
            if cpname in xmlc.availableComponents():
                xmlc.deleteComponent(cpname)
            for ds in [dsname, newds]:
                if ds in xmlc.availableDataSources():
                    xmlc.deleteDataSource(ds)
            if mgname in xmlc.availableSelections():
                xmlc.deleteSelection(mgname)
            xmlc.close()


class FakePool(object):
    """ pool stand-in with element lists """

    def __init__(self, names=None, broken=False):
        self.broken = broken
        self.ExpChannelList = [
            json.dumps({"name": nm, "interfaces": ["CTExpChannel"],
                        "source": "haso:10000/expchan/ctctrl0%s/1/value" % i,
                        "full_name": "expchan/ctctrl0%s/1" % i})
            for i, nm in enumerate(names or [])]
        self.AcqChannelList = list(self.ExpChannelList)
        self.MotorList = []

    def get_attribute_list(self):
        if self.broken:
            raise Exception("Pool is not exported")
        return ["AcqChannelList", "ExpChannelList", "MotorList"]

    def name(self):
        return "pool/test/1"


class FakeProfileSelector(dict):
    """ selector stand-in for ProfileManager """

    class Backend(object):
        supportsMntGrps = True

    def __init__(self, pools, available=True, error=None):
        dict.__init__(self)
        self.pools = pools
        self.available = available
        self.error = error
        self.backend = self.Backend()
        self["MntGrp"] = "mg1"
        self["DataSourceSelection"] = json.dumps(
            {"ct01": True, "ct02": True})
        self["DataSourcePreselection"] = "{}"
        self["OrderedChannels"] = json.dumps(["ct01", "ct02"])
        self["UnplottedComponents"] = "[]"
        self["Timer"] = json.dumps(["ct01"])
        self["PreselectingDataSources"] = "[]"
        self["ChannelProperties"] = json.dumps(
            {"label": {"ct01": "c1"},
             "__poolelements__": ["ct01", "ct02"]})

    def getPools(self):
        if self.error:
            raise Exception(self.error)
        return self.pools

    def allPoolsAvailable(self):
        if self.error:
            raise Exception(self.error)
        return self.available


class PoolSyncTest(unittest.TestCase):
    """ SyncPoolDataSources without servers, #192 """

    def test_unreadable_pools(self):
        from nxsrecconfig.ProfileManager import ProfileManager
        for pools in [[FakePool(["ct02"]), FakePool(broken=True)], []]:
            selector = FakeProfileSelector(pools)
            before = dict(selector)
            pm = ProfileManager(selector)
            pm.syncPoolDataSources = True
            with self.assertLogs("nxsrecconfig", "WARNING") as cm:
                self.assertFalse(pm.syncPoolElements())
            # nothing is removed if a pool cannot be read or no pools
            self.assertEqual(dict(selector), before)
            self.assertTrue(any("pools cannot be read" in msg
                                for msg in cm.output))

        # readable pools
        selector = FakeProfileSelector([FakePool(["ct02"]), FakePool()])
        pm = ProfileManager(selector)
        self.assertFalse(pm.syncPoolElements())
        pm.syncPoolDataSources = True
        with self.assertLogs("nxsrecconfig", "WARNING") as cm:
            self.assertTrue(pm.syncPoolElements())
        self.assertTrue(any("ct01 removed from pools is removed from the "
                            "profile 'mg1'" in msg for msg in cm.output))
        self.assertTrue(any("timer ct01 is replaced by ct02" in msg
                            for msg in cm.output))
        self.assertEqual(json.loads(selector["DataSourceSelection"]),
                         {"ct02": True})
        self.assertEqual(json.loads(selector["Timer"]), ["ct02"])
        self.assertEqual(json.loads(selector["ChannelProperties"]),
                         {"label": {}, "__poolelements__": ["ct02"]})
        # nothing more to change
        self.assertFalse(pm.syncPoolElements())

    def test_missing_pools(self):
        from nxsrecconfig.ProfileManager import ProfileManager
        for kwargs, msg in [
                ({"available": False}, "not all pools are available"),
                ({"error": "Door '' cannot be found"},
                 "pools cannot be found: Door '' cannot be found")]:
            # ct01 is in a pool which is not available
            selector = FakeProfileSelector([FakePool(["ct02"])], **kwargs)
            before = dict(selector)
            pm = ProfileManager(selector)
            pm.syncPoolDataSources = True
            with self.assertLogs("nxsrecconfig", "WARNING") as cm:
                self.assertFalse(pm.syncPoolElements())
            self.assertEqual(dict(selector), before)
            self.assertTrue(any(msg in out for out in cm.output), cm.output)

    def test_malformed_variables(self):
        from nxsrecconfig.ProfileManager import ProfileManager
        selector = FakeProfileSelector([FakePool(["ct01", "ct02"])])
        selector["UnplottedComponents"] = "not a json"
        pm = ProfileManager(selector)
        pm.syncPoolDataSources = True
        # malformed variables are replaced by defaults
        self.assertTrue(pm.syncPoolElements())
        self.assertEqual(json.loads(selector["UnplottedComponents"]), [])
        self.assertFalse(pm.syncPoolElements())

    def test_switch_profile_resync(self):
        from nxsrecconfig.ProfileManager import ProfileManager
        # ct01 is removed from the pool but still in the mntgrp
        selector = FakeProfileSelector([FakePool(["ct02"])])
        stored = []
        selector.storeSelection = lambda: stored.append(True)
        pm = ProfileManager(selector)
        pm.syncPoolDataSources = True
        fetched = []

        def fetch(sync=False, syncPool=True):
            fetched.append((sync, syncPool))

        def importMntGrp(jconf):
            # the import adds ct01 back
            dsg = json.loads(selector["DataSourceSelection"])
            dsg["ct01"] = True
            selector["DataSourceSelection"] = json.dumps(dsg)
            return True

        pm.fetchProfile = fetch
        pm.mntGrpConfiguration = lambda: "{}"
        pm._ProfileManager__updateConfigServer = lambda: None
        pm._ProfileManager__setFromMntGrpConf = importMntGrp
        with self.assertLogs("nxsrecconfig", "WARNING"):
            pm.switchProfile(toActive=False)
        # the profile is synchronized after the import
        self.assertEqual(fetched, [(True, False)])
        self.assertEqual(json.loads(selector["DataSourceSelection"]),
                         {"ct02": True})
        self.assertEqual(json.loads(selector["Timer"]), ["ct02"])
        self.assertEqual(stored, [True])

    def test_macroserver_pools_available(self):
        from nxsrecconfig.MacroServerPools import MacroServerPools
        msp = MacroServerPools.__new__(MacroServerPools)
        calls = []
        # pool2 is not available at the first update and pool3 never
        states = [(["p1", "p2"], ["p1"]), (["p1", "p2"], ["p1", "p2"]),
                  (["p1", "p3"], ["p1"]), (["p1", "p3"], ["p1"])]

        def update(door):
            names, pools = states[len(calls)]
            calls.append(door)
            msp._MacroServerPools__poolNames = names
            msp._MacroServerPools__pools = pools

        msp.updateMacroServer = update
        msp._MacroServerPools__pools = []
        msp._MacroServerPools__poolNames = []
        self.assertTrue(msp.allPoolsAvailable("d1"))
        self.assertEqual(len(calls), 2)
        # cached pools
        self.assertTrue(msp.allPoolsAvailable("d1"))
        self.assertEqual(len(calls), 2)
        msp._MacroServerPools__pools = []
        self.assertFalse(msp.allPoolsAvailable("d1"))
        self.assertEqual(len(calls), 4)


if __name__ == '__main__':
    unittest.main()
