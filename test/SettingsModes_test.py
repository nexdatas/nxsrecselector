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


if __name__ == '__main__':
    unittest.main()
