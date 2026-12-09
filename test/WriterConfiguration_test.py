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
# \file WriterConfiguration_test.py
# unittests for the writer configuration of a selector profile
#
import json
import unittest

import numpy

import nxsrecconfig.WriterConfiguration as WCModule
from nxsrecconfig.WriterConfiguration import (
    WriterConfiguration, NumpyEncoder, valueRefVDS, channelValueDType,
    valueRefFrames)


class Desc(object):
    """ sardana channel description stand-in """

    def __init__(self, name, shape=None, dtype="float64"):
        self.name = name
        self.shape = shape or []
        self.dtype = dtype


class Log(object):
    """ logger collecting messages """

    def __init__(self):
        self.messages = []

    def debug(self, msg):
        self.messages.append(("debug", msg))

    def info(self, msg):
        self.messages.append(("info", msg))

    def warning(self, msg):
        self.messages.append(("warning", msg))

    def warnings(self):
        return [m for (k, m) in self.messages if k == "warning"]


class FakeSelector(object):
    """ selector stand-in recording commands """

    def __init__(self, components=None, cpsources=None, selected=None,
                 mandatory=None, timers=None, available=None):
        self.components = list(components or [])
        self.cpsources = cpsources or {}
        self.selected = list(selected or [])
        self.mandatory = list(mandatory or [])
        self.timers = list(timers or [])
        self.available = list(available or self.cpsources.keys())
        self.configVariables = json.dumps({"keep": "me"})
        self.stepdatasources = '["old"]'
        self.linkdatasources = '[]'
        self.cachecomponent = ""
        self.calls = []
        self.broken = None
        self.writerConfVars = None
        self.writerStepDss = None

    def availableComponents(self):
        return list(self.available)

    def selectedDataSources(self):
        self.calls.append("selectedDataSources")
        return list(self.selected)

    def mandatoryComponents(self):
        return list(self.mandatory)

    def componentSources(self, cps):
        self.calls.append(("componentSources", list(cps)))
        if self.broken in cps:
            raise Exception("component '%s' is broken" % self.broken)
        return json.dumps([dict(ds, cpname=cp) for cp in cps
                           for ds in self.cpsources.get(cp, [])])

    def availableTimers(self):
        return list(self.timers)

    def createDynamicComponent(self, params):
        self.calls.append(("createDynamicComponent", params))
        return "__dynamic_component__1"

    def removeDynamicComponent(self, name):
        self.calls.append(("removeDynamicComponent", name))

    def updateConfigVariables(self):
        self.calls.append("updateConfigVariables")

    def createWriterConfiguration(self, cps):
        self.writerConfVars = json.loads(self.configVariables)
        self.writerStepDss = json.loads(self.stepdatasources)
        self.calls.append(("createWriterConfiguration", sorted(cps)))
        return "<definition/>"


def source(name, strategy="STEP", dstype="CLIENT", record=None):
    return {"dsname": name, "strategy": strategy, "dstype": dstype,
            "record": record or name, "parentobj": "field"}


ALIASES = {"tango://haso:10000/expchan/ctctrl01/1": "exp_c01",
           "expchan/ctctrl01/2": "exp_c02",
           "motor/motctrl01/1": "mot01"}


def getalias(name):
    """ alias lookup like tango: names without '/' are aliases """
    return name if "/" not in name else ALIASES.get(name)


class WriterConfigurationTest(unittest.TestCase):

    def profile(self, **kwargs):
        conf = {
            "ComponentsFromMntGrp": False,
            "DynamicComponents": True,
            "OptionalComponents": json.dumps([]),
            "DataSourcePreselection": json.dumps({"ds_init": True,
                                                  "ds_off": False}),
            "ConfigVariables": json.dumps({"entryname": "scan"}),
            "OrderedChannels": json.dumps(["exp_c02", "exp_c01", "mot01"]),
        }
        conf.update(kwargs)
        return conf

    def env(self):
        return {
            "ref_moveables": ["mot01"],
            "datadesc": [Desc("tango://haso:10000/expchan/ctctrl01/1"),
                         Desc("expchan/ctctrl01/2", [2], "int32"),
                         Desc("motor/motctrl01/1")],
        }

    def test_create(self):
        selector = FakeSelector(
            components=["slit1"],
            cpsources={"slit1": [source("exp_c01"),
                                 source("ds_init", "INIT", "TANGO")]},
            selected=["exp_c01", "exp_c02"],
            mandatory=["default"], timers=["exp_t01"])
        variables = {"serialno": "_00012"}
        log = Log()
        wc = WriterConfiguration(selector, self.profile(), variables, log,
                                 getalias=getalias)
        userdata = {"title": "my scan"}
        xml = wc.create(self.env(), userdata)
        self.assertEqual(xml, "<definition/>")

        # channels without components go to the dynamic component
        dcp = [c for c in selector.calls
               if c[0] == "createDynamicComponent"][0][1]
        stepdss = json.loads(dcp[0])
        self.assertEqual(sorted(stepdss), ["exp_c02", "mot01"])
        channels = json.loads(dcp[1])
        names = sorted(ch["name"] for ch in channels)
        self.assertEqual(names, ["expchan/ctctrl01/2", "motor/motctrl01/1",
                                 "title"])
        self.assertTrue({"name": "expchan/ctctrl01/2", "shape": [2],
                         "dtype": "int32", "strategy": "STEP"} in channels)
        self.assertTrue({"name": "title", "shape": [], "dtype": "str",
                         "strategy": "INIT"} in channels)
        self.assertEqual(json.loads(dcp[2]), ["ds_init"])

        # writer configuration of the selected and dynamic components
        self.assertEqual(
            selector.calls[-1],
            ("createWriterConfiguration",
             sorted(["slit1", "__dynamic_component__1"])))
        self.assertEqual(wc.dynamicCP, "__dynamic_component__1")
        self.assertEqual(selector.writerConfVars["entryname"], "scan")
        self.assertEqual(selector.writerConfVars["serialno"], "_00012")
        self.assertEqual(
            sorted(selector.writerConfVars["nexus_components"].split()),
            sorted(["slit1", "__dynamic_component__1"]))
        self.assertEqual(selector.writerConfVars["mgchannels"],
                         "exp_c02 exp_c01 mot01")
        self.assertEqual(selector.writerConfVars["timers"], "exp_t01")
        step = selector.writerConfVars["nexus_step_datasources"].split()
        self.assertEqual(step[0], "mot01")
        self.assertEqual(sorted(step), ["exp_c01", "exp_c02", "mot01"])
        self.assertEqual(selector.writerConfVars["nexus_init_datasources"],
                         "title ds_init")
        self.assertEqual(sorted(selector.writerStepDss),
                         ["exp_c01", "exp_c02", "mot01"])
        self.assertTrue("updateConfigVariables" in selector.calls)

        # selector variables are restored
        self.assertEqual(json.loads(selector.configVariables),
                         {"entryname": "scan"})
        self.assertEqual(selector.stepdatasources, '["old"]')
        self.assertEqual(variables["nexus_components"],
                         selector.writerConfVars["nexus_components"])
        self.assertEqual(userdata, {"title": "my scan"})
        self.assertEqual(wc.aliases, ["exp_c02", "exp_c01", "mot01"])

        wc.removeDynamicComponent()
        self.assertEqual(selector.calls[-1],
                         ("removeDynamicComponent",
                          "__dynamic_component__1"))

    def test_user_data_keys(self):
        selector = FakeSelector(
            components=["slit1"],
            cpsources={"slit1": [source("sample_name", "INIT")]})
        wc = WriterConfiguration(selector, self.profile(), {}, Log(),
                                 getalias=getalias)
        userdata = {"sample_name": "water", "beam energy": 7.5,
                    "beam energy@units": "keV"}
        wc.create({"datadesc": []}, userdata)
        dcp = [c for c in selector.calls
               if c[0] == "createDynamicComponent"][0][1]
        channels = json.loads(dcp[1])
        self.assertEqual(channels, [
            {"name": "beam_energy", "shape": [], "dtype": "float",
             "strategy": "INIT", "units": "keV"}])
        self.assertEqual(userdata["beam_energy"], 7.5)
        self.assertEqual(userdata["sample_name"], "water")

    def test_odd_mntgrp(self):
        selector = FakeSelector(
            components=["slit1"],
            cpsources={"slit1": [source("exp_c01")]},
            selected=["exp_c01"])
        log = Log()
        wc = WriterConfiguration(selector, {}, {}, log,
                                 getalias=getalias, oddmntgrp=True)
        wc.create(self.env(), {})
        self.assertTrue("selectedDataSources" not in selector.calls)
        # no user components, the channels go to the dynamic component
        dcp = [c for c in selector.calls
               if c[0] == "createDynamicComponent"][0][1]
        self.assertEqual(sorted(json.loads(dcp[0])),
                         ["exp_c01", "exp_c02", "mot01"])
        self.assertEqual(log.warnings(), ["ConfigVariables cannot be found"])

    def test_cache_component(self):
        selector = FakeSelector(
            components=["slit1"],
            cpsources={"__configuration_mg1": [source("exp_c01"),
                                               source("mot01")]},
            selected=["exp_c01"])
        selector.cachecomponent = "__configuration_mg1"
        wc = WriterConfiguration(selector, self.profile(), {}, Log(),
                                 getalias=getalias,
                                 moveables=lambda: ["mot01", "mot02"])
        wc.create(self.env(), {})
        self.assertEqual(wc.moveableDataSources, ["mot01"])
        dcp = [c for c in selector.calls
               if c[0] == "createDynamicComponent"][0][1]
        self.assertEqual(sorted(json.loads(dcp[2])), ["ds_init", "mot01"])
        self.assertEqual(
            selector.calls[-1],
            ("createWriterConfiguration",
             sorted(["__configuration_mg1", "__dynamic_component__1"])))

    def test_no_dynamic_components(self):
        selector = FakeSelector(
            components=["slit1"],
            cpsources={"slit1": [source("exp_c01")]},
            selected=["exp_c01"])
        log = Log()
        wc = WriterConfiguration(
            selector, self.profile(DynamicComponents=False), {}, log,
            getalias=getalias)
        wc.create(self.env(), {})
        dcp = [c for c in selector.calls
               if c[0] == "createDynamicComponent"][0][1]
        self.assertEqual(json.loads(dcp[0]), [])
        warnings = log.warnings()
        self.assertTrue(any("'exp_c02' will not be stored" in w
                            for w in warnings))
        self.assertTrue(any("'mot01' will not be stored" in w
                            for w in warnings))

    def test_empty_dynamic_component_is_skipped(self):
        # all channels are written by the component, nothing is preselected
        selector = FakeSelector(
            components=["slit1"],
            cpsources={"slit1": [source("exp_c01"), source("exp_c02"),
                                 source("mot01")]})
        wc = WriterConfiguration(
            selector, self.profile(DataSourcePreselection=json.dumps({})),
            {}, Log(), getalias=getalias)
        wc.create(self.env(), {})
        names = [c[0] if isinstance(c, tuple) else c for c in selector.calls]
        self.assertNotIn("createDynamicComponent", names)
        self.assertFalse(wc.dynamicCreated)
        self.assertEqual(wc.dynamicCP,
                         WriterConfiguration.NO_DYNAMIC_COMPONENT)
        created = [c[1] for c in selector.calls
                   if c[0] == "createWriterConfiguration"][0]
        self.assertEqual(created, ["slit1"])
        wc.removeDynamicComponent()
        self.assertNotIn(
            "removeDynamicComponent",
            [c[0] for c in selector.calls if isinstance(c, tuple)])

    def test_dynamic_component_with_user_data(self):
        selector = FakeSelector(
            components=["slit1"],
            cpsources={"slit1": [source("exp_c01"), source("exp_c02"),
                                 source("mot01")]})
        wc = WriterConfiguration(
            selector, self.profile(DataSourcePreselection=json.dumps({})),
            {}, Log(), getalias=getalias)
        # user data without a datasource is written by the dynamic component
        wc.create(self.env(), {"sample": "water"})
        self.assertTrue(wc.dynamicCreated)
        created = [c[1] for c in selector.calls
                   if c[0] == "createWriterConfiguration"][0]
        self.assertIn("__dynamic_component__1", created)
        wc.removeDynamicComponent()
        self.assertIn(("removeDynamicComponent", "__dynamic_component__1"),
                      selector.calls)

    def test_dynamic_component_without_other_components(self):
        # no components, e.g. a missing profile, and nothing to add
        selector = FakeSelector()
        wc = WriterConfiguration(
            selector, self.profile(DynamicComponents=False,
                                   DataSourcePreselection=json.dumps({})),
            {}, Log(), getalias=getalias)
        wc.create(self.env(), {})
        # the component list of createWriterConfiguration is not empty
        self.assertTrue(wc.dynamicCreated)
        created = [c[1] for c in selector.calls
                   if c[0] == "createWriterConfiguration"][0]
        self.assertEqual(created, ["__dynamic_component__1"])

    def test_failing_dynamic_component_is_removed(self):
        class Failing(FakeSelector):
            def createDynamicComponent(self, params):
                self.calls.append(("createDynamicComponent", params))
                raise Exception("timeout")

        selector = Failing(
            components=["slit1"], cpsources={"slit1": [source("exp_c01")]})
        wc = WriterConfiguration(
            selector, self.profile(), {}, Log(), getalias=getalias)
        with self.assertRaises(Exception):
            wc.create(self.env(), {"sample": "water"})
        # the component may be stored by the configuration server
        self.assertTrue(wc.dynamicCreated)
        wc.removeDynamicComponent()
        self.assertIn("removeDynamicComponent",
                      [c[0] for c in selector.calls if isinstance(c, tuple)])

    def test_dict_channels(self):
        selector = FakeSelector(components=[], cpsources={})
        wc = WriterConfiguration(
            selector, self.profile(), {}, Log(),
            getalias=lambda name: name.split(":")[-1])
        wc.create({"datadesc": [
            {"name": "diode:diode", "shape": [], "dtype": "float64"},
            {"name": "lima:image", "shape": [512, 512], "dtype": "uint16"}]},
            {})
        dcp = [c for c in selector.calls
               if c[0] == "createDynamicComponent"][0][1]
        self.assertEqual(sorted(json.loads(dcp[0])), ["diode", "image"])
        self.assertEqual(sorted(ch["name"] for ch in json.loads(dcp[1])),
                         ["diode:diode", "lima:image"])

    def test_vars_and_encoder(self):
        selector = FakeSelector()
        selector.profileConfiguration = "{"
        log = Log()
        wc = WriterConfiguration(selector, {"A": "{", "B": '{"x": 1}'},
                                 log=log)
        self.assertEqual(wc.confVar("A", 5, True), 5)
        self.assertEqual(wc.confVar("B", 5, True), {"x": 1})
        self.assertEqual(wc.confVar("B", 5), '{"x": 1}')
        self.assertEqual(wc.confVar("C", 6), 6)
        self.assertEqual(wc.confVar("B", 7, pass_default=True), 7)
        self.assertEqual(wc.serverVar("profileConfiguration", 8, True), 8)
        self.assertEqual(wc.serverVar("stepdatasources", 8, True), ["old"])
        self.assertEqual(log.warnings(), [
            "A = '{' cannot be decoded", "C cannot be found",
            "profileConfiguration = '{' cannot be decoded"])
        self.assertEqual(
            WriterConfiguration.shortName("tango://haso:10000/a/b/c"),
            "a/b/c")
        self.assertEqual(WriterConfiguration.shortName("exp_c01"),
                         "exp_c01")
        self.assertEqual(
            json.loads(json.dumps(
                [numpy.int16(3), numpy.float32(1.5), numpy.bool_(True),
                 numpy.array([1, 2])], cls=NumpyEncoder)),
            [3, 1.5, True, [1, 2]])

    def test_component_sources_at_once(self):
        selector = FakeSelector(
            components=["slit1", "slit2"],
            cpsources={"slit1": [source("exp_c01")],
                       "slit2": [source("exp_c02")]},
            selected=["exp_c01", "exp_c02"])
        wc = WriterConfiguration(selector, self.profile(), {}, Log(),
                                 getalias=getalias)
        wc.create(self.env(), {})
        calls = [c for c in selector.calls if c[0] == "componentSources"]
        self.assertEqual(len(calls), 1)
        self.assertEqual(sorted(calls[0][1]), ["slit1", "slit2"])
        # both channels are found in the components
        dcp = [c for c in selector.calls
               if c[0] == "createDynamicComponent"][0][1]
        self.assertEqual(sorted(json.loads(dcp[0])), ["mot01"])

    def test_component_sources_fallback(self):
        selector = FakeSelector(
            components=["slit1", "slit2"],
            cpsources={"slit1": [source("exp_c01")],
                       "slit2": [source("exp_c02")]},
            selected=["exp_c01", "exp_c02"])
        selector.broken = "slit2"
        log = Log()
        wc = WriterConfiguration(selector, self.profile(), {}, log,
                                 getalias=getalias)
        wc.create(self.env(), {})
        calls = [c for c in selector.calls if c[0] == "componentSources"]
        # one call for all components, then one call per component
        self.assertEqual(len(calls), 3)
        self.assertEqual(sorted(c[1][0] for c in calls[1:]),
                         ["slit1", "slit2"])
        self.assertEqual(
            [w for w in log.warnings() if "wrongly defined" in w],
            ["Component 'slit2' wrongly defined in DB!"])
        # the channel of the working component is still found
        dcp = [c for c in selector.calls
               if c[0] == "createDynamicComponent"][0][1]
        self.assertEqual(sorted(json.loads(dcp[0])), ["exp_c02", "mot01"])


class ValueRefTest(unittest.TestCase):
    """ value references of channels in dynamic components (#144) """

    H5REF = "h5file:///data/{scan}/img_{index:05d}.h5::/entry/data/data"

    def channels(self, profile=None, desc=None, log=None, selector=None,
                 **kwargs):
        """ creates the writer configuration of one 2D channel

        :returns: channel description passed to the dynamic component
        """
        selector = selector or FakeSelector(components=[], cpsources={})
        conf = {"ComponentsFromMntGrp": False, "DynamicComponents": True,
                "ConfigVariables": "{}"}
        conf.update(profile or {})
        wc = WriterConfiguration(
            selector, conf, {}, log or Log(),
            getalias=lambda name: name.split("/")[-1], **kwargs)
        if desc is None:
            desc = Desc("lima/image", [512, 256], "uint16")
        wc.create({"datadesc": [desc]}, {})
        dcp = [c for c in selector.calls
               if c[0] == "createDynamicComponent"][0][1]
        return json.loads(dcp[1])[0]

    def test_value_ref_vds(self):
        cases = [
            ({"value_ref": True, "value_ref_pattern": self.H5REF,
              "dtype": "uint16", "shape": [512, 256]}, True),
            ({"value_ref": True, "value_ref_pattern": " H5FILE://a.h5::/d",
              "dtype": "float64", "shape": [1024]}, True),
            ({"value_ref": True, "value_ref_pattern": "file:///a.tiff",
              "dtype": "uint16", "shape": [512, 256]}, False),
            ({"value_ref": True, "value_ref_pattern": "",
              "dtype": "uint16", "shape": [512, 256]}, False),
            ({"value_ref": True, "value_ref_pattern": self.H5REF,
              "dtype": "string", "shape": [512, 256]}, False),
            ({"value_ref": True, "value_ref_pattern": self.H5REF,
              "dtype": "str", "shape": [512, 256]}, False),
            # frames of an unknown shape
            ({"value_ref": True, "value_ref_pattern": self.H5REF,
              "dtype": "uint16", "shape": []}, False),
            ({"value_ref": True, "value_ref_pattern": self.H5REF,
              "dtype": "uint16"}, False),
            ({"value_ref": True, "value_ref_pattern": self.H5REF,
              "dtype": "uint16", "shape": [0, 256]}, False),
            ({"value_ref": False, "value_ref_pattern": self.H5REF,
              "dtype": "uint16", "shape": [512, 256]}, False),
            ({"value_ref_pattern": self.H5REF, "dtype": "uint16",
              "shape": [512, 256]}, False),
            (None, False),
        ]
        for desc, vds in cases:
            self.assertEqual(valueRefVDS(desc), vds, desc)

    def test_channel_description(self):
        desc = Desc("lima/image", [512, 256], "uint16")
        desc.value_ref_enabled = True
        desc.value_ref_pattern = self.H5REF
        log = Log()
        ch = self.channels(desc=desc, log=log)
        self.assertEqual(ch["value_ref"], True)
        self.assertEqual(ch["value_ref_pattern"], self.H5REF)
        self.assertEqual(ch["shape"], [512, 256])
        self.assertTrue(valueRefVDS(ch))
        self.assertFalse(any("value references" in m
                             for (k, m) in log.messages))

    def test_profile_channel_properties(self):
        props = json.dumps({"value_ref_enabled": {"image": "True"},
                            "value_ref_pattern": {"image": self.H5REF}})
        ch = self.channels({"ChannelProperties": props})
        self.assertEqual(ch["value_ref"], True)
        self.assertEqual(ch["value_ref_pattern"], self.H5REF)
        self.assertTrue(valueRefVDS(ch))

        # other channels and disabled references
        props = json.dumps({"value_ref_enabled": {"other": True,
                                                  "image": "False"},
                            "value_ref_pattern": {"image": self.H5REF}})
        ch = self.channels({"ChannelProperties": props})
        self.assertTrue("value_ref" not in ch)
        self.assertTrue("value_ref_pattern" not in ch)

    def test_channel_description_precedence(self):
        props = json.dumps({"value_ref_enabled": {"image": True},
                            "value_ref_pattern": {"image": "file:///a"}})
        desc = Desc("lima/image", [512, 256], "uint16")
        desc.value_ref_enabled = False
        ch = self.channels({"ChannelProperties": props}, desc)
        self.assertTrue("value_ref" not in ch)

        desc.value_ref_enabled = True
        desc.value_ref_pattern = self.H5REF
        ch = self.channels({"ChannelProperties": props}, desc)
        self.assertEqual(ch["value_ref_pattern"], self.H5REF)

        # the pattern of the profile when the scan does not provide it
        desc = Desc("lima/image", [512, 256], "uint16")
        desc.value_ref_enabled = True
        ch = self.channels({"ChannelProperties": props}, desc)
        self.assertEqual(ch["value_ref_pattern"], "file:///a")

    def test_string_references(self):
        props = json.dumps({"value_ref_enabled": {"image": True},
                            "value_ref_pattern": {"image": "file:///a.tif"}})
        log = Log()
        ch = self.channels({"ChannelProperties": props}, log=log)
        self.assertEqual(ch["value_ref"], True)
        self.assertFalse(valueRefVDS(ch))
        # one reference string per scan point, not a frame of strings
        self.assertEqual(ch["shape"], [])
        self.assertEqual(ch["dtype"], "string")
        infos = [m for (k, m) in log.messages
                 if k == "info" and "value references" in m]
        self.assertEqual(len(infos), 1)
        self.assertTrue("image" in infos[0] and "strings" in infos[0])

    def test_channel_units(self):
        # units of the channel, i.e. data_units of the measurement group
        for units in ["mm", "keV"]:
            desc = Desc("ct/counter", [], "float64")
            desc.data_units = units
            self.assertEqual(self.channels(desc=desc)["unit"], units)
            ch = self.channels(desc={"name": "ct/counter", "shape": [],
                                     "dtype": "float64",
                                     "data_units": units})
            self.assertEqual(ch["unit"], units)
        # attributes without units and descriptions without data_units
        for units in [None, "", "No unit"]:
            desc = Desc("ct/counter", [], "float64")
            desc.data_units = units
            self.assertTrue("unit" not in self.channels(desc=desc))
        self.assertTrue(
            "unit" not in self.channels(desc=Desc("ct/counter")))

    def test_string_references_without_units(self):
        props = json.dumps({"value_ref_enabled": {"image": True},
                            "value_ref_pattern": {"image": "file:///a.tif"}})
        desc = Desc("lima/image", [512, 256], "uint16")
        desc.data_units = "counts"
        ch = self.channels({"ChannelProperties": props}, desc=desc)
        self.assertEqual(ch["dtype"], "string")
        self.assertTrue("unit" not in ch)
        # frames of virtual datasets keep their units
        props = json.dumps({"value_ref_enabled": {"image": True},
                            "value_ref_pattern": {"image": self.H5REF}})
        ch = self.channels({"ChannelProperties": props}, desc=desc)
        self.assertTrue(valueRefVDS(ch))
        self.assertEqual(ch["unit"], "counts")

    def test_frame_dtype_from_value_attribute(self):
        """ sardana reports the ValueRef dtype, i.e. str, when the
        measurement group does not store the channel dtype """
        names = []

        def value_dtype(name):
            names.append(name)
            return "uint16"

        props = json.dumps({"value_ref_enabled": {"image": True},
                            "value_ref_pattern": {"image": self.H5REF}})
        original = WCModule.channelValueDType
        WCModule.channelValueDType = value_dtype
        try:
            for dtype in ["str", "string"]:
                names[:] = []
                desc = Desc("tango://h:10000/lima/image", [512, 256], dtype)
                ch = self.channels({"ChannelProperties": props}, desc)
                self.assertEqual(ch["dtype"], "uint16")
                self.assertTrue(valueRefVDS(ch))
                self.assertEqual(names, ["tango://h:10000/lima/image"])

            # a numeric dtype of the scan is kept
            names[:] = []
            desc = Desc("lima/image", [512, 256], "int32")
            ch = self.channels({"ChannelProperties": props}, desc)
            self.assertEqual(ch["dtype"], "int32")
            self.assertEqual(names, [])

            # no lookup for string references or unknown shapes
            for pattern, shape in [("file:///a.tif", [512, 256]),
                                   (self.H5REF, [])]:
                pr = json.dumps({"value_ref_enabled": {"image": True},
                                 "value_ref_pattern": {"image": pattern}})
                desc = Desc("lima/image", shape, "str")
                ch = self.channels({"ChannelProperties": pr}, desc)
                self.assertEqual(ch["dtype"], "string")
                self.assertEqual(ch["shape"], [])
                self.assertFalse(valueRefVDS(ch))
            self.assertEqual(names, [])

            # no lookup without value references
            desc = Desc("lima/image", [512, 256], "str")
            ch = self.channels(desc=desc)
            self.assertEqual(ch["dtype"], "str")
            self.assertEqual(names, [])
        finally:
            WCModule.channelValueDType = original

    def test_frame_dtype_unknown(self):
        props = json.dumps({"value_ref_enabled": {"image": True},
                            "value_ref_pattern": {"image": self.H5REF}})
        for fdtype in [None, "string", "encoded"]:
            original = WCModule.channelValueDType
            WCModule.channelValueDType = lambda name: fdtype
            try:
                log = Log()
                desc = Desc("lima/image", [512, 256], "str")
                ch = self.channels({"ChannelProperties": props}, desc, log)
            finally:
                WCModule.channelValueDType = original
            self.assertEqual(ch["dtype"], "string")
            self.assertEqual(ch["shape"], [])
            self.assertFalse(valueRefVDS(ch))
            self.assertTrue(any("stored as strings" in m
                                for (k, m) in log.messages))

    def test_value_refs_without_vds(self):
        """ e.g. scans published in blissdata streams, where the writer
        of the streams creates the virtual datasets """
        props = json.dumps({"value_ref_enabled": {"image": True},
                            "value_ref_pattern": {"image": self.H5REF}})
        log = Log()
        ch = self.channels({"ChannelProperties": props}, log=log,
                           valuerefvds=False)
        # a field of frames
        self.assertTrue("value_ref" not in ch)
        self.assertTrue("value_ref_pattern" not in ch)
        self.assertEqual(ch["shape"], [512, 256])
        self.assertEqual(ch["dtype"], "uint16")
        self.assertFalse(any("value references" in m
                             for (k, m) in log.messages))

        # the frame dtype from the Value attribute
        original = WCModule.channelValueDType
        WCModule.channelValueDType = lambda name: "int32"
        try:
            desc = Desc("lima/image", [512, 256], "str")
            ch = self.channels({"ChannelProperties": props}, desc,
                               valuerefvds=False)
        finally:
            WCModule.channelValueDType = original
        self.assertEqual(ch["dtype"], "int32")
        self.assertEqual(ch["shape"], [512, 256])
        self.assertTrue("value_ref" not in ch)

        # references to other files are strings
        pr = json.dumps({"value_ref_enabled": {"image": True},
                         "value_ref_pattern": {"image": "file:///a.tif"}})
        ch = self.channels({"ChannelProperties": pr}, valuerefvds=False)
        self.assertEqual(ch["shape"], [])
        self.assertEqual(ch["dtype"], "string")

        # by default, virtual datasets
        ch = self.channels({"ChannelProperties": props})
        self.assertTrue(valueRefVDS(ch))

    def test_value_ref_vds_switch(self):
        """ the value_ref_vds channel property and ValueRefVDS of the
        selector, #144 """

        class OldSelector(FakeSelector):
            def read_attribute(self, name):
                raise Exception("no attribute %s" % name)

        class ProxySelector(FakeSelector):
            def __init__(self, value):
                FakeSelector.__init__(self)
                self.value = value

            def read_attribute(self, name):
                class Attr(object):
                    pass
                attr = Attr()
                attr.value = self.value if name == "ValueRefVDS" else None
                return attr

        def selector(value=None):
            sel = FakeSelector(components=[], cpsources={})
            if value is not None:
                sel.valueRefVDS = value
            return sel

        for sel, prop, vds in [
                # defaults of selectors
                (selector(), None, True),
                (selector(True), None, True),
                (selector(False), None, False),
                (ProxySelector(True), None, True),
                (ProxySelector(False), None, False),
                (OldSelector(), None, True),
                # channel properties
                (selector(False), True, True),
                (selector(False), "True", True),
                (selector(True), False, False),
                (selector(True), "false", False),
                (ProxySelector(False), True, True),
                (OldSelector(), False, False)]:
            props = {"value_ref_enabled": {"image": True},
                     "value_ref_pattern": {"image": self.H5REF}}
            if prop is not None:
                props["value_ref_vds"] = {"image": prop, "other": True}
            log = Log()
            ch = self.channels({"ChannelProperties": json.dumps(props)},
                               log=log, selector=sel)
            self.assertEqual(ch["value_ref"], True)
            self.assertEqual(valueRefVDS(ch), vds, (sel, prop))
            if vds:
                self.assertEqual(ch["shape"], [512, 256])
                self.assertEqual(ch["dtype"], "uint16")
            else:
                # one reference string per scan point
                self.assertEqual(ch["shape"], [])
                self.assertEqual(ch["dtype"], "string")
                self.assertTrue(any("ValueRefVDS is off" in m
                                    for (k, m) in log.messages))

        # no frame dtype lookup of string references
        names = []
        original = WCModule.channelValueDType
        WCModule.channelValueDType = lambda name: names.append(name)
        try:
            props = {"value_ref_enabled": {"image": True},
                     "value_ref_pattern": {"image": self.H5REF},
                     "value_ref_vds": {"image": False}}
            ch = self.channels({"ChannelProperties": json.dumps(props)},
                               desc=Desc("lima/image", [512, 256], "str"))
        finally:
            WCModule.channelValueDType = original
        self.assertEqual(names, [])
        self.assertEqual(ch["dtype"], "string")

    def test_value_ref_frames(self):
        """ references to frames of multi-frame datasets, #144 """
        for pattern, frames in [
                ("h5file:///a/b.h5::/entry/data[{index}]", True),
                ("H5FILE:///a/b_{scan}.h5:: /entry/data[ {index} ] ", True),
                ("h5file:///a/b.h5::/entry/data[3]", True),
                ("h5file:///a/b.h5::/entry/data", False),
                ("h5file:///a/b[1].h5::/entry/data", False),
                ("h5file:///a/b.h5", False),
                ("file:///a/b.h5::/entry/data[{index}]", False),
                ("", False),
                (None, False)]:
            self.assertEqual(valueRefFrames(pattern), frames, pattern)

        # the frame references keep the virtual datasets
        pattern = "h5file:///a/b.h5::/entry/data[{index}]"
        props = json.dumps({"value_ref_enabled": {"image": True},
                            "value_ref_pattern": {"image": pattern}})
        ch = self.channels({"ChannelProperties": props})
        self.assertTrue(valueRefVDS(ch))
        self.assertEqual(ch["value_ref_pattern"], pattern)

    def test_channel_value_dtype_without_device(self):
        self.assertEqual(
            channelValueDType("tango://localhost:1/no/such/device"), None)

    def test_without_value_refs(self):
        ch = self.channels()
        self.assertTrue("value_ref" not in ch)
        ch = self.channels({"ChannelProperties": "not json"})
        self.assertTrue("value_ref" not in ch)


if __name__ == '__main__':
    unittest.main()
