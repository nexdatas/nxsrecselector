#!/usr/bin/env python
#   This file is part of nexdatas - Tango Server for NeXus data writer
#
#    Copyright (C) 2012-2026 DESY, Jan Kotanski <jkotan@mail.desy.de>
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
# \package test nexdatas
# \file BlissScanMeta_test.py
# unittests for the BLISS user scan metadata of selector profiles
#
import base64
import contextlib
import copy
import enum
import json
import sys
import types
import unittest

import numpy

from nxsrecconfig import BlissH5Map
from nxsrecconfig.BlissScanMeta import (
    NXSScanMeta, h5map_value, h5map_to_nxdict, entry_metadata, log_summary)

try:
    from WriterConfiguration_test import FakeSelector, Log, source
except ImportError:
    from .WriterConfiguration_test import FakeSelector, Log, source

try:
    from nxswriter.TangoDataWriter import WRITERS
    # nxswriter >= 3.26.0 with nxstools >= 4.73.0
    WRITER = "h5map" in WRITERS
except Exception:
    WRITER = False

try:
    from bliss.scanning.scan_meta import ScanMeta, META_TIMING
    BLISS = True
except Exception:
    BLISS = False


XML = """<?xml version='1.0'?>
<definition>
  <group type="NXentry" name="scan_00012">
    <field name="title" type="NX_CHAR">
      <strategy mode="INIT"/>
      <datasource type="CLIENT" name="title">
        <record name="title"/>
      </datasource>
    </field>
    <field name="end_time" type="NX_DATE_TIME">
      <strategy mode="FINAL"/>
      <datasource type="CLIENT" name="end_time">
        <record name="end_time"/>
      </datasource>
    </field>
    <group type="NXinstrument" name="instrument">
      <group type="NXsource" name="source">
        <field name="name" type="NX_CHAR">PETRA III
          <attribute name="short_name" type="NX_CHAR">P3</attribute>
        </field>
        <field name="energy" type="NX_FLOAT64" units="GeV">
          <strategy mode="INIT"/>
          <datasource type="CLIENT" name="energy">
            <record name="energy"/>
          </datasource>
        </field>
      </group>
      <group type="NXdetector" name="detector">
        <field name="counts" type="NX_INT32">
          <strategy mode="STEP"/>
          <datasource type="CLIENT" name="exp_c01">
            <record name="exp_c01"/>
          </datasource>
        </field>
      </group>
    </group>
    <group type="NXdata" name="data">
      <link name="energy" target="/scan_00012/instrument/source/energy"/>
      <link name="end_time" target="/scan_00012/end_time"/>
      <link name="counts" target="/scan_00012/instrument/detector/counts"/>
    </group>
  </group>
</definition>
"""


class ProfileSelector(FakeSelector):
    """ selector stand-in with profiles """

    def __init__(self, profiles=None, xml=XML, **kwargs):
        FakeSelector.__init__(self, **kwargs)
        self.profiles = profiles or {}
        self.mntGrp = "default"
        self.profileConfiguration = "{}"
        self.xml = xml

    def availableProfiles(self):
        return list(self.profiles.keys())

    def fetchProfile(self):
        self.calls.append(("fetchProfile", self.mntGrp))
        self.profileConfiguration = json.dumps(self.profiles[self.mntGrp])

    def createWriterConfiguration(self, cps):
        FakeSelector.createWriterConfiguration(self, cps)
        return self.xml


class Scan(object):
    """ BLISS scan stand-in """

    def __init__(self, **scan_info):
        self.scan_info = scan_info


def profile(**kwargs):
    conf = {
        "ComponentsFromMntGrp": False,
        "DynamicComponents": True,
        "UserData": json.dumps({"energy": 6.0}),
        "ConfigVariables": json.dumps({"entryname": "scan"}),
    }
    conf.update(kwargs)
    return conf


@contextlib.contextmanager
def fake_scan_meta():
    """ bliss.scanning.scan_meta stand-in with the used API """

    class META_TIMING(enum.Flag):
        START = enum.auto()
        END = enum.auto()
        PREPARED = enum.auto()

    class Category(object):
        def __init__(self, name, metadata, timing):
            self.name = name
            self._metadata = metadata
            self._timing = timing

        @property
        def metadata(self):
            return self._metadata.setdefault(self.name, {})

        @property
        def timing(self):
            return self._timing.setdefault(self.name, META_TIMING.START)

        @timing.setter
        def timing(self, timing):
            self._timing[self.name] = timing

        def set(self, name, values):
            self.metadata[name] = values

        def remove(self, name):
            self.metadata.pop(name, None)

    class ScanMeta(object):
        _CATEGORIES = {"instrument", "positioners", "technique"}

        def __init__(self):
            self._metadata = {}
            self._timing = {}

        @classmethod
        def categories_names(cls):
            return sorted(cls._CATEGORIES)

        @classmethod
        def add_categories(cls, names):
            cls._CATEGORIES.update(s.lower() for s in names)

        @classmethod
        def remove_categories(cls, names):
            cls._CATEGORIES -= {s.lower() for s in names}

        def _scan_meta_category(self, category):
            if category in self._CATEGORIES:
                return Category(category, self._metadata, self._timing)

    module = types.ModuleType("bliss.scanning.scan_meta")
    module.ScanMeta = ScanMeta
    module.META_TIMING = META_TIMING
    module.get_user_scan_meta = ScanMeta
    names = ["bliss", "bliss.scanning", "bliss.scanning.scan_meta"]
    old = {name: sys.modules.get(name) for name in names}
    sys.modules["bliss"] = types.ModuleType("bliss")
    sys.modules["bliss.scanning"] = types.ModuleType("bliss.scanning")
    sys.modules["bliss.scanning.scan_meta"] = module
    try:
        yield module
    finally:
        for name, mod in old.items():
            if mod is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = mod


class BlissScanMetaTest(unittest.TestCase):

    def test_h5map_value(self):
        self.assertEqual(h5map_value("text"), "text")
        self.assertEqual(h5map_value(["a", "b"]), ["a", "b"])
        self.assertEqual(
            h5map_value({"type": "inline", "dtype": "int32",
                         "value": [1, 2]}), [1, 2])
        arr = numpy.array([[1.5, 2.5]], dtype="<f4")
        self.assertEqual(
            h5map_value({"type": "inline_b64", "dtype": "<f4",
                         "shape": [1, 2],
                         "value": base64.b64encode(
                             arr.tobytes()).decode()}),
            [[1.5, 2.5]])
        self.assertEqual(
            h5map_value({"type": "stream", "stream": "diode"}), None)

    def test_h5map_to_nxdict(self):
        h5map = {
            "type": "group",
            "attributes": {"NX_class": "NXsource"},
            "children": {
                "name": {"type": "dataset", "value": "PETRA III",
                         "attributes": {"short_name": "P3"}},
                "energy": {"type": "dataset", "value": {
                    "type": "inline", "dtype": "float64", "value": 6.0}},
                "counts": {"type": "dataset", "value": {
                    "type": "stream", "stream": "exp_c01"}},
                "sub": {"type": "group",
                        "attributes": {"NX_class": "NXcollection"}},
                "lnk": {"type": "soft_link", "target_path": "/a/b"},
                "ext": {"type": "external_link", "target_file": "f.h5",
                        "target_path": "/c"},
            },
        }
        self.assertEqual(h5map_to_nxdict(h5map), {
            "@NX_class": "NXsource",
            "name": "PETRA III",
            "name@short_name": "P3",
            "energy": 6.0,
            "sub": {"@NX_class": "NXcollection"},
            ">lnk": "/a/b",
            ">ext": "f.h5::/c",
        })

    def test_entry_metadata(self):
        def grp(nxclass, children):
            return {"type": "group", "attributes": {"NX_class": nxclass},
                    "children": children}

        def lnk(target):
            return {"type": "soft_link", "target_path": target}

        h5map = grp("NXroot", {
            "nexus_logs": grp("NXcollection", {
                "log": {"type": "dataset", "value": "log"}}),
            "scan_1": grp("NXentry", {
                "title": {"type": "dataset", "value": "ascan"},
                "empty": grp("NXcollection", {
                    "sub": grp("NXcollection", {})}),
                "instrument": grp("NXinstrument", {
                    "source": grp("NXsource", {
                        "energy": {"type": "dataset", "value": 6.0}}),
                    "rel": lnk("source/energy"),
                }),
                "data": grp("NXdata", {
                    "energy": lnk("/scan_1/instrument/source/energy"),
                    "counts": lnk("/scan_1/instrument/detector/counts"),
                    "ext": {"type": "external_link",
                            "target_file": "f.h5", "target_path": "/x"},
                    "other": lnk("/scan_2/title"),
                }),
                "onlydangling": grp("NXdata", {
                    "counts": lnk("/scan_1/instrument/detector/counts"),
                }),
            }),
        })
        self.assertEqual(entry_metadata(h5map), {
            "title": "ascan",
            "instrument": {
                "@NX_class": "NXinstrument",
                "source": {"@NX_class": "NXsource", "energy": 6.0},
                ">rel": "source/energy",
            },
            "data": {
                "@NX_class": "NXdata",
                ">energy": "../instrument/source/energy",
                ">ext": "f.h5::/x",
            },
        })

    @unittest.skipUnless(WRITER, "nxswriter or nxstools not available")
    def test_scan(self):
        selector = ProfileSelector(
            profiles={"mg1": profile()},
            components=["source"],
            cpsources={"source": [source("energy", "INIT"),
                                  source("exp_c01")]})
        log = Log()
        meta = NXSScanMeta(selector, profile="mg1",
                           userdata=lambda scan: {"sample": "water"},
                           log=log)
        scan = Scan(scan_nb=12, title="ascan roby 0 1 2 0.1",
                    filename="/tmp/nxsscanmeta_test.h5",
                    start_time="2026-11-26T10:00:00+01:00",
                    npoints=3, count_time=0.1,
                    channels={"axis:roby": {}, "diode:diode": {}})
        self.assertEqual(meta(None), None)

        init = meta(scan)
        self.assertEqual(selector.mntGrp, "mg1")
        self.assertTrue(("fetchProfile", "mg1") in selector.calls)
        self.assertEqual(init["title"], "ascan roby 0 1 2 0.1")
        self.assertTrue("end_time" not in init)
        source_ = init["instrument"]["source"]
        self.assertEqual(source_["@NX_class"], "NXsource")
        # scalars are stored as in the NXSDataWriter files
        self.assertEqual(source_["energy"], [6.0])
        self.assertEqual(source_["energy@units"], "GeV")
        self.assertEqual(source_["energy@nexdatas_strategy"], "INIT")
        self.assertEqual(source_["name"].strip(), "PETRA III")
        self.assertEqual(source_["name@short_name"], "P3")
        # STEP fields are written by BLISS
        self.assertTrue("detector" not in init["instrument"])
        self.assertEqual(init["data"], {
            "@NX_class": "NXdata",
            ">energy": "../instrument/source/energy"})
        json.dumps(init)

        # scan variables and channels in the writer configuration
        conf = selector.writerConfVars
        self.assertEqual(conf["serialno"], "_00012")
        self.assertEqual(conf["scan_id"], 12)
        self.assertEqual(conf["npoints"], 3)
        self.assertEqual(conf["measurement_group"], "mg1")
        self.assertEqual(conf["entryname"], "scan")
        dcp = [c for c in selector.calls
               if c[0] == "createDynamicComponent"][0][1]
        self.assertEqual(sorted(json.loads(dcp[0])),
                         ["axis:roby", "diode:diode"])
        names = sorted(ch["name"] for ch in json.loads(dcp[1]))
        self.assertEqual(names, ["axis:roby", "diode:diode", "sample"])
        self.assertTrue(("removeDynamicComponent", "__dynamic_component__1")
                        in selector.calls)

        scan.scan_info["end_time"] = "2026-11-26T10:01:00+01:00"
        final = meta(scan)
        self.assertEqual(final["end_time"], "2026-11-26T10:01:00+01:00")
        self.assertTrue("title" not in final)
        # INIT fields were provided at the scan start,
        # static fields without strategy come again
        source_ = final["instrument"]["source"]
        self.assertTrue("energy" not in source_)
        self.assertEqual(source_["name"].strip(), "PETRA III")
        self.assertEqual(final["data"][">end_time"], "../end_time")
        json.dumps(final)

        # a new scan opens a new entry
        init2 = meta(Scan(scan_nb=13, title="ct 1"))
        self.assertEqual(init2["title"], "ct 1")

    def test_log_summary(self):
        summary = log_summary("mg1", {
            "nexus_components": "source __dynamic_component__1 slit source",
            "nexus_init_datasources": "energy title",
            "nexus_step_datasources": "exp_c01 roby",
            "mgchannels": "roby exp_c01",
        }, "module")
        self.assertEqual(summary["@NX_class"], "NXcollection")
        self.assertEqual(summary["profile"], "mg1")
        # removed dynamic components are not listed
        self.assertEqual(summary["components"], ["slit", "source"])
        self.assertEqual(summary["init_datasources"], ["energy", "title"])
        self.assertEqual(summary["step_datasources"], ["exp_c01", "roby"])
        # channels in their order
        self.assertEqual(summary["channels"], ["roby", "exp_c01"])
        self.assertEqual(summary["config_device"], "module")
        self.assertEqual(summary["python_version"], sys.version)
        import nxsrecconfig
        self.assertEqual(summary["nxsrecselector_version"],
                         nxsrecconfig.__version__)
        json.dumps(summary)
        # empty values are not stored
        summary = log_summary()
        self.assertEqual(
            sorted(ky for ky in summary
                   if not ky.endswith("_version")), ["@NX_class"])

    @unittest.skipUnless(WRITER, "nxswriter or nxstools not available")
    def test_scan_logs(self):
        selector = ProfileSelector(
            profiles={"mg1": profile()},
            components=["source"],
            cpsources={"source": [source("energy", "INIT"),
                                  source("exp_c01")]})
        selector.configDevice = "p09/nxsconfigserver/1"
        meta = NXSScanMeta(selector, profile="mg1", log=Log())
        scan = Scan(scan_nb=12, title="ascan", channels={"axis:roby": {}},
                    filename="/tmp/nxsscanmeta_logs.h5")
        init = meta(scan)
        logs = init["nexus_logs"]
        self.assertEqual(logs["@NX_class"], "NXcollection")
        self.assertEqual(logs["profile"], "mg1")
        self.assertTrue("source" in logs["components"])
        self.assertFalse(any(cp.startswith("__dynamic_component__")
                             for cp in logs["components"]))
        self.assertEqual(logs["config_device"], "p09/nxsconfigserver/1")
        self.assertTrue("nexus__entry__1_xml" not in json.dumps(init))
        final = meta(scan)
        # the summary is stored at the scan start
        self.assertTrue("nexus_logs" not in final)

        # without the summary
        if BLISS:
            scanmeta = ScanMeta()
        else:
            context = fake_scan_meta()
            fake = context.__enter__()
            scanmeta = fake.ScanMeta()
        try:
            meta.register(scanmeta, h5map=False, logs=False)
            init = meta(Scan(scan_nb=13, title="ct 1"))
            self.assertTrue("nexus_logs" not in init)
        finally:
            meta.unregister()
            if not BLISS:
                context.__exit__(None, None, None)
        # unregister restores the defaults
        init = meta(Scan(scan_nb=14, title="ct 1"))
        self.assertTrue("nexus_logs" in init)

    @unittest.skipUnless(WRITER, "nxswriter or nxstools not available")
    def test_session(self):
        class Session(object):
            def __init__(self):
                self.calls = []

            def scanStarted(self, scan_info):
                self.calls.append(("started", scan_info["scan_nb"]))

            def scanEnded(self, scan_info):
                self.calls.append(("ended", scan_info["scan_nb"]))
                raise RuntimeError("redis down")

        session = Session()
        log = Log()
        meta = NXSScanMeta(ProfileSelector(profiles={"mg1": profile()}),
                           profile="mg1", userdata={"energy": 7.0},
                           log=log, session=session)
        scan = Scan(scan_nb=5, title="ct")
        meta(scan)
        self.assertEqual(session.calls, [("started", 5)])
        final = meta(scan)
        self.assertEqual(session.calls, [("started", 5), ("ended", 5)])
        # errors of the session do not break the scan metadata
        self.assertTrue("end_time" in final)
        self.assertTrue(any("redis down" in w for w in log.warnings()))

    @unittest.skipUnless(WRITER, "nxswriter or nxstools not available")
    def test_missing_profile(self):
        selector = ProfileSelector(profiles={"mg1": profile()},
                                   components=["source"])
        log = Log()
        meta = NXSScanMeta(selector, profile="mg2",
                           userdata={"energy": 7.0}, log=log)
        init = meta.start(Scan(scan_nb=1, title="ct"))
        self.assertEqual(init["title"], "ct")
        self.assertEqual(init["instrument"]["source"]["energy"], [7.0])
        self.assertEqual(selector.mntGrp, "mg2")
        self.assertTrue(all(c[0] != "fetchProfile" for c in selector.calls
                            if isinstance(c, tuple)))
        self.assertTrue(any("mg2" in w for w in log.warnings()))
        # profile variables are not used
        self.assertTrue("entryname" not in selector.writerConfVars)

    @unittest.skipUnless(WRITER, "nxswriter or nxstools not available")
    def test_bad_configuration(self):
        selector = ProfileSelector(profiles={"mg1": profile()},
                                   xml="<definition><group></definition>")
        meta = NXSScanMeta(selector, profile="mg1", log=Log())
        scan = Scan(scan_nb=1, title="ct")
        self.assertRaises(Exception, meta, scan)
        # the scan has no open entry, i.e. the next call starts it
        selector.xml = XML
        init = meta(scan)
        self.assertEqual(init["title"], "ct")

    def test_register(self):
        if BLISS:
            self.check_register(ScanMeta, META_TIMING)
        else:
            with fake_scan_meta() as module:
                self.check_register(module.ScanMeta, module.META_TIMING)

    def check_register(self, scanmetaclass, timing):
        scanmeta = scanmetaclass()
        meta = NXSScanMeta(ProfileSelector(), profile="mg1")
        meta.register(scanmeta)
        self.assertTrue("" in scanmetaclass.categories_names())
        cat = scanmeta._scan_meta_category("")
        self.assertTrue(cat.metadata["nexdatas"] is meta)
        self.assertEqual(cat.timing, timing.START | timing.END)
        meta.unregister()
        self.assertTrue("nexdatas" not in cat.metadata)
        scanmetaclass.remove_categories([""])

    @unittest.skipUnless(WRITER, "nxswriter or nxstools not available")
    def test_register_without_h5maps(self):
        """ links and XML logs with BLISS older than 2.3.0, i.e. without
        h5maps, are reported instead of raising """
        selector = ProfileSelector(
            profiles={"mg1": profile()}, components=["source"],
            cpsources={"source": [source("energy", "INIT"),
                                  source("exp_c01")]})
        log = Log()
        meta = NXSScanMeta(selector, profile="mg1", log=log)

        def install(*args, **kwargs):
            raise ImportError("No module named 'bliss.scanning.h5map_hooks'")

        original = BlissH5Map.installHook
        BlissH5Map.installHook = install
        if BLISS:
            scanmeta = ScanMeta()
        else:
            context = fake_scan_meta()
            fake = context.__enter__()
            scanmeta = fake.ScanMeta()
        try:
            for links, xmllogs, messages in [
                    (True, False, ["STEP fields are not linked"]),
                    (False, True, ["XML configuration is not stored"]),
                    (True, True, ["STEP fields are not linked",
                                  "XML configuration is not stored"]),
                    (False, False, [])]:
                log.messages[:] = []
                meta.register(scanmeta, links=links, xmllogs=xmllogs)
                warnings = log.warnings()
                self.assertEqual(len(warnings), len(messages), warnings)
                for message in messages:
                    self.assertTrue(any(message in w for w in warnings))
                # the scan metadata is provided without the h5map hook
                scan = Scan(scan_nb=12, title="ascan",
                            filename="/tmp/nxsscanmeta_old.h5",
                            channels={"axis:roby": {}})
                init = meta(scan)
                self.assertEqual(init["title"], "ascan")
                self.assertTrue("nexus_logs" in init)
                self.assertEqual(
                    init["instrument"]["source"]["energy"], [6.0])
                scan.scan_info["end_time"] = "2026-12-07T10:00:00+01:00"
                self.assertTrue("end_time" in meta(scan))
                meta.unregister()
        finally:
            BlissH5Map.installHook = original
            meta.unregister()
            if not BLISS:
                context.__exit__(None, None, None)


class FakeScanModule(object):
    """ stand-in of bliss.scanning.scan with the h5map generator """

    def __init__(self, mapping):
        self.mapping = mapping
        self.scan_info_to_h5map = self.generate

    def generate(self, scan_info, configurable, flat,
                 multivalue_positioners):
        return {scan_info["filename"]: copy.deepcopy(self.mapping)}


def bliss_mapping():
    """ provides a BLISS-like h5map of a scan file """
    def grp(nxclass, children):
        return {"type": "group", "attributes": {"NX_class": nxclass},
                "children": children}

    def stream(name):
        return {"type": "dataset", "attributes": {},
                "value": {"type": "stream", "stream": name}}

    return {"type": "group", "attributes": {}, "children": {
        "12.1": grp("NXentry", {
            "title": {"type": "dataset", "attributes": {},
                      "value": "ascan"},
            "instrument": grp("NXinstrument", {
                "exp_c01": grp("NXdetector", {"data": stream(
                    "nxsds:exp_c01")}),
                "roby": grp("NXpositioner", {"value": stream("axis:roby")}),
                "nxsds": grp("NXcollection", {"label": {
                    "type": "dataset", "attributes": {},
                    "value": ["a", "b"]}}),
            }),
            "measurement": grp("NXcollection", {
                "exp_c01": {"type": "soft_link",
                            "target_path": "/12.1/instrument/exp_c01/data"},
            }),
        })}}


class FakeHookRegistry(object):
    """ stand-in of bliss.scanning.h5map_hooks """

    class META_TIMING(enum.Flag):
        START = enum.auto()
        END = enum.auto()

    def __init__(self):
        self.hooks = []

    def add_h5map_hook(self, hook):
        if hook not in self.hooks:
            self.hooks.append(hook)

    def remove_h5map_hook(self, hook):
        if hook in self.hooks:
            self.hooks.remove(hook)

    def apply_h5map_hooks(self, scan, mappings, timing):
        for hook in list(self.hooks):
            result = hook(scan, mappings, timing)
            if result is not None:
                mappings = result
        return mappings


class BlissH5MapTest(unittest.TestCase):

    def tearDown(self):
        BlissH5Map.uninstallHook()

    def test_stream_names(self):
        names = BlissH5Map.streamNames(
            ["axis:roby", "p201:ct1", "nxsds:exp_c01", "lima1:image:roi"])
        self.assertEqual(names["roby"], "axis:roby")
        self.assertEqual(names["p201_ct1"], "p201:ct1")
        self.assertEqual(names["exp_c01"], "nxsds:exp_c01")
        self.assertEqual(names["nxsds_exp_c01"], "nxsds:exp_c01")
        self.assertEqual(names["lima1_image_roi"], "lima1:image:roi")

    def test_apply(self):
        overlay = {"type": "group", "attributes": {}, "children": {
            "title": {"type": "step", "stream": "axis:roby"},
            "instrument": {"type": "group",
                           "attributes": {"NX_class": "NXinstrument"},
                           "children": {
                               "detector": {
                                   "type": "group",
                                   "attributes": {"NX_class": "NXdetector"},
                                   "children": {
                                       "counts": {"type": "step",
                                                  "stream": "nxsds:exp_c01"},
                                       "label": {"type": "step",
                                                 "stream": "nxsds:label"},
                                       "missing": {"type": "step",
                                                   "stream": "p201:ct9"}}},
                               "empty": {
                                   "type": "group", "attributes": {},
                                   "children": {"x": {"type": "step",
                                                      "stream": "no:x"}}}}}}}
        mapping = bliss_mapping()
        self.assertEqual(BlissH5Map.addProfileLinks(mapping, overlay), 2)
        entry = mapping["children"]["12.1"]
        # existing items are kept
        self.assertEqual(entry["children"]["title"]["value"], "ascan")
        detector = entry["children"]["instrument"]["children"]["detector"]
        self.assertEqual(detector["attributes"], {"NX_class": "NXdetector"})
        self.assertEqual(detector["children"], {
            "counts": {"type": "soft_link",
                       "target_path": "/12.1/instrument/exp_c01/data"},
            "label": {"type": "soft_link",
                      "target_path": "/12.1/instrument/nxsds/label"}})
        # groups without links are not created
        self.assertTrue(
            "empty" not in entry["children"]["instrument"]["children"])

    @unittest.skipUnless(WRITER, "nxswriter or nxstools not available")
    def test_registry_links(self):
        registry = FakeHookRegistry()
        timing = registry.META_TIMING
        hook = BlissH5Map.installHook(registry=registry)
        self.assertEqual(registry.hooks, [hook.blissHook])
        self.assertTrue(hook.module is None)
        # installed once
        self.assertTrue(BlissH5Map.installHook(registry=registry) is hook)
        self.assertEqual(len(registry.hooks), 1)

        selector = ProfileSelector(profiles={"mg1": profile()},
                                   components=["source"])
        meta = NXSScanMeta(selector, profile="mg1",
                           userdata={"energy": 7.0}, log=Log())
        if BLISS:
            scanmeta = ScanMeta()
        else:
            context = fake_scan_meta()
            fake = context.__enter__()
            scanmeta = fake.ScanMeta()
        try:
            meta.register(scanmeta, links=True)
            scan = Scan(scan_nb=12, title="ascan",
                        filename="/tmp/nxsscanmeta_links.h5",
                        channels={"axis:roby": {}, "nxsds:exp_c01": {}})
            meta(scan)
            fname = "/tmp/nxsscanmeta_links.h5"
            for tm in [timing.START, timing.END]:
                mappings = registry.apply_h5map_hooks(
                    scan, {fname: bliss_mapping()}, tm)
                entry = mappings[fname]["children"]["12.1"]
                self.assertEqual(
                    entry["children"]["instrument"]["children"][
                        "detector"]["children"]["counts"],
                    {"type": "soft_link",
                     "target_path": "/12.1/instrument/exp_c01/data"})
                self.assertEqual(
                    entry["children"]["data"]["children"]["counts"][
                        "target_path"], "/12.1/instrument/exp_c01/data")
            # the overlay is removed at the END timing
            self.assertEqual(hook.overlays, {})
            mappings = registry.apply_h5map_hooks(
                scan, {fname: bliss_mapping()}, timing.START)
            self.assertEqual(mappings[fname], bliss_mapping())
        finally:
            meta.unregister()
            if not BLISS:
                context.__exit__(None, None, None)
        # the hook is removed
        self.assertEqual(registry.hooks, [])

    def test_registry_failure(self):
        registry = FakeHookRegistry()
        log = Log()
        hook = BlissH5Map.installHook(registry=registry, log=log)
        scan = Scan(scan_nb=1, filename="/tmp/f.h5")
        hook.setOverlay(scan.scan_info, {"children": {
            "x": {"type": "step", "stream": "a:b"}}})

        class Broken(dict):
            def get(self, key, default=None):
                raise RuntimeError("broken mapping")

        # a wrong mapping is reported, the overlay removed at the end
        mappings = {"/tmp/f.h5": Broken()}
        self.assertEqual(registry.apply_h5map_hooks(
            scan, mappings, registry.META_TIMING.END), mappings)
        self.assertTrue(log.warnings())
        self.assertEqual(hook.overlays, {})

    @unittest.skipUnless(WRITER, "nxswriter or nxstools not available")
    def test_links(self):
        module = FakeScanModule(bliss_mapping())
        hook = BlissH5Map.installHook(module)
        self.assertTrue(module.scan_info_to_h5map is hook)
        selector = ProfileSelector(profiles={"mg1": profile()},
                                   components=["source"])
        meta = NXSScanMeta(selector, profile="mg1",
                           userdata={"energy": 7.0}, log=Log())
        if BLISS:
            scanmeta = ScanMeta()
        else:
            context = fake_scan_meta()
            fake = context.__enter__()
            scanmeta = fake.ScanMeta()
        try:
            meta.register(scanmeta, links=True)
            scan = Scan(scan_nb=12, title="ascan",
                        filename="/tmp/nxsscanmeta_links.h5",
                        channels={"axis:roby": {}, "nxsds:exp_c01": {}})
            init = meta(scan)
            # STEP fields are not in the metadata
            self.assertTrue("detector" not in init["instrument"])

            mappings = module.scan_info_to_h5map(
                scan.scan_info, True, True, False)
            entry = mappings["/tmp/nxsscanmeta_links.h5"]["children"]["12.1"]
            instrument = entry["children"]["instrument"]
            detector = instrument["children"]["detector"]
            self.assertEqual(detector["attributes"],
                             {"NX_class": "NXdetector"})
            self.assertEqual(detector["children"]["counts"], {
                "type": "soft_link",
                "target_path": "/12.1/instrument/exp_c01/data"})
            # links to STEP fields
            self.assertEqual(entry["children"]["data"], {
                "type": "group", "attributes": {"NX_class": "NXdata"},
                "children": {"counts": {
                    "type": "soft_link",
                    "target_path": "/12.1/instrument/exp_c01/data"}}})
            # other files and scans are not changed
            other = module.scan_info_to_h5map(
                {"filename": "/tmp/other.h5", "scan_nb": 12}, True, True,
                False)
            self.assertEqual(other["/tmp/other.h5"], bliss_mapping())

            scan.scan_info["end_time"] = "2026-11-27T10:00:00+01:00"
            meta(scan)
            scan.scan_info["end_reason"] = "SUCCESS"
            mappings = module.scan_info_to_h5map(
                scan.scan_info, True, True, False)
            entry = mappings["/tmp/nxsscanmeta_links.h5"]["children"]["12.1"]
            self.assertTrue("detector" in
                            entry["children"]["instrument"]["children"])
            # the scan is finished
            mappings = module.scan_info_to_h5map(
                scan.scan_info, True, True, False)
            self.assertEqual(mappings["/tmp/nxsscanmeta_links.h5"],
                             bliss_mapping())
        finally:
            meta.unregister()
            if not BLISS:
                context.__exit__(None, None, None)
        # the hook is removed
        self.assertEqual(module.scan_info_to_h5map, module.generate)

    def test_entry_fields(self):
        h5map = {"type": "group", "attributes": {}, "children": {
            "nexus_logs": {"type": "group",
                           "attributes": {"NX_class": "NXcollection"},
                           "children": {"log": {"type": "dataset",
                                                "value": "x"}}},
            "scan_1": {
                "type": "group", "attributes": {"NX_class": "NXentry"},
                "children": {
                    "title": {"type": "dataset", "value": "ascan"},
                    "source": {
                        "type": "group",
                        "attributes": {"NX_class": "NXsource"},
                        "children": {
                            "current": {
                                "type": "dataset",
                                "attributes": {"mode": {
                                    "type": "inline", "dtype": "int16",
                                    "value": 3}},
                                "value": {"type": "inline",
                                          "dtype": "float32",
                                          "value": [99.5]}},
                            "counts": {"type": "dataset", "value": {
                                "type": "stream", "stream": "a:b"}},
                            "vds": {"type": "virtual_dataset"},
                            "lnk": {"type": "soft_link",
                                    "target_path": "/x"}}}}}}}
        self.assertEqual(BlissH5Map.entryFields(h5map), {
            "title": "ascan",
            "source@NX_class": "NXsource",
            "source/current": {"type": "inline", "dtype": "float32",
                               "value": [99.5]},
            "source/current@mode": {"type": "inline", "dtype": "int16",
                                    "value": 3}})

    def test_data_values(self):
        self.assertEqual(BlissH5Map.dataArray(None), None)
        self.assertEqual(BlissH5Map.dataArray(
            {"type": "stream", "stream": "a:b"}), None)
        value = BlissH5Map.dataArray(
            {"type": "inline", "dtype": "float32", "value": [1.5]})
        self.assertEqual(value.dtype.name, "float32")
        array = numpy.array([[1, 2], [3, 4]], dtype="uint16")
        value = BlissH5Map.dataArray({
            "type": "inline_b64", "dtype": "<u2", "shape": [2, 2],
            "value": base64.b64encode(array.tobytes()).decode()})
        self.assertTrue(numpy.array_equal(value, array))
        self.assertTrue(BlissH5Map.sameValues(
            value, numpy.array([[1, 2], [3, 4]])))
        self.assertTrue(BlissH5Map.sameValues(
            numpy.array(1.1, dtype="float32"),
            numpy.array(float(numpy.float32(1.1)))))
        self.assertFalse(BlissH5Map.sameValues(
            numpy.array([1.5]), numpy.array(1.5)))
        self.assertTrue(BlissH5Map.sameValues(
            numpy.array(b"abc"), numpy.array("abc")))
        self.assertTrue(BlissH5Map.typedItem(
            {"type": "inline", "dtype": "int16", "value": 3}))
        self.assertFalse(BlissH5Map.typedItem(
            {"type": "inline", "dtype": "float64", "value": 3.0}))
        self.assertFalse(BlissH5Map.typedItem(
            {"type": "inline", "dtype": "str", "value": "a"}))
        self.assertFalse(BlissH5Map.typedItem(3))

    def fields_mapping(self):
        """ BLISS-like h5map with plain values of profile fields """
        def grp(nxclass, children, **attrs):
            attrs["NX_class"] = nxclass
            return {"type": "group", "attributes": attrs,
                    "children": children}
        return {"type": "group", "attributes": {}, "children": {
            "12.1": grp("NXentry", {
                "title": {"type": "dataset", "attributes": {},
                          "value": "ascan"},
                "start_time": {"type": "dataset", "attributes": {},
                               "value": "bliss time"},
                "instrument": grp("NXinstrument", {
                    "source": grp("NXsource", {
                        "current": {"type": "dataset",
                                    "attributes": {"mode": 3,
                                                   "units": "mA"},
                                    "value": [99.5]},
                        "vec": {"type": "dataset", "attributes": {},
                                "value": [1, 2, 3]}})})})}}

    FIELDS = {
        "title": "ascan",
        "start_time": "profile time",
        "instrument/source/current": {
            "type": "inline", "dtype": "float32", "value": [99.5]},
        "instrument/source/current@mode": {
            "type": "inline", "dtype": "int16", "value": 3},
        "instrument/source/current@units": "mA",
        "instrument/source/vec": {
            "type": "inline", "dtype": "uint8", "value": [1, 2, 3]},
        "instrument/missing": {
            "type": "inline", "dtype": "int8", "value": 1},
    }

    def test_apply_fields(self):
        mapping = self.fields_mapping()
        log = Log()
        reported = set()
        self.assertEqual(BlissH5Map.applyFields(
            mapping, self.FIELDS, log, reported=reported), 3)
        entry = mapping["children"]["12.1"]["children"]
        source = entry["instrument"]["children"]["source"]["children"]
        self.assertEqual(source["current"]["value"], {
            "type": "inline", "dtype": "float32", "value": [99.5]})
        self.assertEqual(source["current"]["attributes"], {
            "mode": {"type": "inline", "dtype": "int16", "value": 3},
            "units": "mA"})
        self.assertEqual(source["vec"]["value"], {
            "type": "inline", "dtype": "uint8", "value": [1, 2, 3]})
        # BLISS keeps its own items
        self.assertEqual(entry["start_time"]["value"], "bliss time")
        self.assertEqual(entry["title"]["value"], "ascan")
        self.assertEqual(len(log.warnings()), 1)
        self.assertTrue("/12.1/start_time" in log.warnings()[0])
        # reported once
        BlissH5Map.applyFields(
            self.fields_mapping(), self.FIELDS, log, reported=reported)
        self.assertEqual(len(log.warnings()), 1)

    def test_apply_fields_models(self):
        try:
            from blissdata import h5map
            h5map.Group.model_validate
        except Exception as e:
            self.skipTest(str(e))
        mapping = h5map.Group.model_validate(self.fields_mapping())
        self.assertEqual(BlissH5Map.applyFields(
            mapping, self.FIELDS, Log(),
            items=BlissH5Map.ModelItems()), 3)
        source = mapping.children["12.1"].children["instrument"] \
            .children["source"].children
        value = source["current"].value.decode()
        self.assertEqual(value.dtype.name, "float32")
        self.assertEqual(value.tolist(), [99.5])
        self.assertEqual(
            source["current"].attributes["mode"].decode().dtype.name,
            "int16")
        self.assertEqual(source["vec"].value.decode().dtype.name, "uint8")
        # the typed items are kept in the JSON of the scan info
        dumped = h5map.Group.model_validate(mapping.model_dump(
            mode="json"))
        self.assertEqual(dumped.children["12.1"].children["instrument"]
                         .children["source"].children["current"]
                         .value.decode().dtype.name, "float32")

    def test_overlay_attributes(self):
        h5map = {"type": "group", "attributes": {}, "children": {
            "scan_1": {
                "type": "group", "attributes": {"NX_class": "NXentry"},
                "children": {"data": {
                    "type": "group",
                    "attributes": {"NX_class": "NXdata",
                                   "signal": "counts"},
                    "children": {"counts": {"type": "dataset", "value": {
                        "type": "stream", "stream": "nxsds:exp_c01"}}}}}}}}
        overlay = BlissH5Map.stepOverlay(h5map)
        self.assertEqual(overlay["children"]["data"]["attributes"],
                         {"NX_class": "NXdata", "signal": "counts"})
        # attributes are added to groups of BLISS without overwriting
        mapping = bliss_mapping()
        mapping["children"]["12.1"]["children"]["data"] = {
            "type": "group", "attributes": {"NX_class": "NXdata",
                                            "signal": "bliss"},
            "children": {}}
        overlay["children"]["data"]["attributes"]["axes"] = "roby"
        self.assertEqual(BlissH5Map.addProfileLinks(mapping, overlay), 1)
        data = mapping["children"]["12.1"]["children"]["data"]
        self.assertEqual(data["attributes"], {
            "NX_class": "NXdata", "signal": "bliss", "axes": "roby"})

    @unittest.skipUnless(WRITER, "nxswriter or nxstools not available")
    def test_registry_dtypes(self):
        registry = FakeHookRegistry()
        timing = registry.META_TIMING
        log = Log()
        hook = BlissH5Map.installHook(registry=registry, log=log)
        xml = XML.replace(
            '<field name="energy" type="NX_FLOAT64" units="GeV">',
            '<field name="energy" type="NX_FLOAT32" units="GeV">')
        selector = ProfileSelector(profiles={"mg1": profile()},
                                   components=["source"], xml=xml)
        meta = NXSScanMeta(selector, profile="mg1",
                           userdata={"energy": 7.5}, log=log)
        if BLISS:
            scanmeta = ScanMeta()
        else:
            context = fake_scan_meta()
            fake = context.__enter__()
            scanmeta = fake.ScanMeta()

        def mapping(energy, title="ascan"):
            return {"type": "group", "attributes": {}, "children": {
                "12.1": {
                    "type": "group",
                    "attributes": {"NX_class": "NXentry"},
                    "children": {
                        "title": {"type": "dataset", "attributes": {},
                                  "value": title},
                        "instrument": {
                            "type": "group",
                            "attributes": {"NX_class": "NXinstrument"},
                            "children": {"source": {
                                "type": "group",
                                "attributes": {"NX_class": "NXsource"},
                                "children": {"energy": {
                                    "type": "dataset",
                                    "attributes": {"units": "GeV"},
                                    "value": energy}}}}}}}}}

        fname = "/tmp/nxsscanmeta_dtypes.h5"
        try:
            # the h5map hook is installed without links
            meta.register(scanmeta)
            scan = Scan(scan_nb=12, title="ascan", filename=fname,
                        channels={"axis:roby": {}})
            init = meta(scan)
            energy = init["instrument"]["source"]["energy"]
            mappings = registry.apply_h5map_hooks(
                scan, {fname: mapping(energy, "other")}, timing.START)
            entry = mappings[fname]["children"]["12.1"]["children"]
            value = entry["instrument"]["children"]["source"][
                "children"]["energy"]["value"]
            self.assertEqual(value["dtype"], "float32")
            self.assertEqual(BlissH5Map.dataArray(value).tolist(), [7.5])
            # no links without links=True
            self.assertTrue("data" not in entry)
            # the title of BLISS is kept and reported
            self.assertEqual(entry["title"]["value"], "other")
            self.assertTrue(any("/12.1/title" in w
                                for w in log.warnings()))
            scan.scan_info["end_time"] = "2026-12-07T10:00:00+01:00"
            meta(scan)
            mappings = registry.apply_h5map_hooks(
                scan, {fname: mapping(energy)}, timing.END)
            self.assertEqual(hook.fields, {})
            self.assertEqual(hook.overlays, {})
        finally:
            meta.unregister()
            if not BLISS:
                context.__exit__(None, None, None)
        self.assertEqual(registry.hooks, [])

    LOGS = {
        "python_version": ("3.13", {}),
        "nexus__entry__1_xml": ("<definition/>", {
            "nexdatas_strategy": "CONFIG"}),
    }

    def test_add_logs(self):
        mapping = bliss_mapping()
        log = Log()
        self.assertEqual(BlissH5Map.addLogs(mapping, self.LOGS, log), 2)
        logs = mapping["children"]["12.1"]["children"]["nexus_logs"]
        self.assertEqual(logs["attributes"], {"NX_class": "NXcollection"})
        conf = logs["children"]["configuration"]
        self.assertEqual(conf["attributes"], {"NX_class": "NXcollection"})
        self.assertEqual(conf["children"]["nexus__entry__1_xml"], {
            "type": "dataset", "value": "<definition/>",
            "attributes": {"nexdatas_strategy": "CONFIG"}})
        self.assertEqual(conf["children"]["python_version"]["value"],
                         "3.13")
        # existing fields are kept
        conf["children"]["python_version"]["value"] = "bliss"
        self.assertEqual(BlissH5Map.addLogs(mapping, self.LOGS, log), 0)
        self.assertEqual(conf["children"]["python_version"]["value"],
                         "bliss")

        # the summary group of the scan metadata is extended
        mapping = bliss_mapping()
        entry = mapping["children"]["12.1"]["children"]
        entry["nexus_logs"] = {
            "type": "group", "attributes": {"NX_class": "NXcollection"},
            "children": {"profile": {"type": "dataset", "attributes": {},
                                     "value": "mg1"}}}
        self.assertEqual(BlissH5Map.addLogs(mapping, self.LOGS, log), 2)
        self.assertEqual(
            sorted(entry["nexus_logs"]["children"].keys()),
            ["configuration", "profile"])

        # not a group
        mapping = bliss_mapping()
        entry = mapping["children"]["12.1"]["children"]
        entry["nexus_logs"] = {"type": "dataset", "attributes": {},
                               "value": "x"}
        self.assertEqual(BlissH5Map.addLogs(mapping, self.LOGS, log), 0)
        self.assertTrue(any("/12.1/nexus_logs is not a group" in w
                            for w in log.warnings()))
        self.assertEqual(entry["nexus_logs"]["value"], "x")

    def test_add_logs_models(self):
        try:
            from blissdata import h5map
            h5map.Group.model_validate
        except Exception as e:
            self.skipTest(str(e))
        mapping = h5map.Group.model_validate(bliss_mapping())
        self.assertEqual(BlissH5Map.addLogs(
            mapping, self.LOGS, Log(), items=BlissH5Map.ModelItems()), 2)
        # the logs are kept in the JSON of the scan info
        dumped = h5map.Group.model_validate(
            json.loads(json.dumps(mapping.model_dump(mode="json"))))
        conf = dumped.children["12.1"].children["nexus_logs"] \
            .children["configuration"]
        field = conf.children["nexus__entry__1_xml"]
        self.assertEqual(str(field.value.root), "<definition/>")
        self.assertEqual(
            str(field.attributes["nexdatas_strategy"].root), "CONFIG")
        self.assertEqual(
            str(conf.attributes["NX_class"].root), "NXcollection")

    @unittest.skipUnless(WRITER, "nxswriter or nxstools not available")
    def test_registry_xml_logs(self):
        registry = FakeHookRegistry()
        timing = registry.META_TIMING
        log = Log()
        hook = BlissH5Map.installHook(registry=registry, log=log)
        selector = ProfileSelector(profiles={"mg1": profile()},
                                   components=["source"])
        meta = NXSScanMeta(selector, profile="mg1", log=log)
        if BLISS:
            scanmeta = ScanMeta()
        else:
            context = fake_scan_meta()
            fake = context.__enter__()
            scanmeta = fake.ScanMeta()

        fname = "/tmp/nxsscanmeta_xmllogs.h5"

        def configuration(mappings):
            entry = mappings[fname]["children"]["12.1"]["children"]
            if "nexus_logs" not in entry:
                return None
            return entry["nexus_logs"]["children"]["configuration"][
                "children"]

        try:
            # the XML configuration only in the h5maps
            meta.register(scanmeta, xmllogs=True)
            scan = Scan(scan_nb=12, title="ascan", filename=fname,
                        channels={"axis:roby": {}})
            init = meta(scan)
            self.assertTrue("<definition>" not in json.dumps(init))
            self.assertTrue("nexus_logs" in init)
            conf = configuration(registry.apply_h5map_hooks(
                scan, {fname: bliss_mapping()}, timing.START))
            self.assertEqual(conf["nexus__entry__1_xml"]["value"], XML)
            self.assertEqual(
                conf["nexus__entry__1_xml"]["attributes"][
                    "nexdatas_strategy"], "CONFIG")
            self.assertEqual(conf["python_version"]["value"], sys.version)
            scan.scan_info["end_time"] = "2026-12-07T10:00:00+01:00"
            meta(scan)
            # also in the last h5maps of the scan
            conf = configuration(registry.apply_h5map_hooks(
                scan, {fname: bliss_mapping()}, timing.END))
            self.assertEqual(conf["nexus__entry__1_xml"]["value"], XML)
            self.assertEqual(hook.logs, {})

            # configurations larger than the limit
            meta.unregister()
            hook = BlissH5Map.installHook(registry=registry, log=log)
            meta.register(scanmeta, xmllogs=True, xmllimit=100)
            scan = Scan(scan_nb=13, title="ascan", filename=fname)
            meta(scan)
            self.assertTrue(any("is larger than 100 bytes" in w
                                for w in log.warnings()))
            mappings = registry.apply_h5map_hooks(
                scan, {fname: bliss_mapping()}, timing.START)
            self.assertEqual(configuration(mappings), None)
            meta(scan)

            # without the XML configuration by default
            meta.unregister()
            hook = BlissH5Map.installHook(registry=registry, log=log)
            meta.register(scanmeta)
            scan = Scan(scan_nb=14, title="ascan", filename=fname)
            meta(scan)
            mappings = registry.apply_h5map_hooks(
                scan, {fname: bliss_mapping()}, timing.START)
            self.assertEqual(configuration(mappings), None)
            meta(scan)
        finally:
            meta.unregister()
            if not BLISS:
                context.__exit__(None, None, None)
        self.assertEqual(registry.hooks, [])

    def test_overlay_step_attributes(self):
        h5map = {"type": "group", "attributes": {}, "children": {
            "scan_1": {
                "type": "group", "attributes": {"NX_class": "NXentry"},
                "children": {
                    "sample": {
                        "type": "group",
                        "attributes": {"NX_class": "NXsample"},
                        "children": {"x": {
                            "type": "dataset",
                            "attributes": {
                                "units": "mm",
                                "transformation_type": "translation",
                                "vector": {"type": "inline",
                                           "dtype": "float32",
                                           "value": [1, 0, 0]},
                                "type": "NX_FLOAT32",
                                "nexdatas_strategy": "STEP",
                                "nexdatas_source": "<datasource/>"},
                            "value": {"type": "stream",
                                      "stream": "axis:roby"}}}},
                    "data": {
                        "type": "group",
                        "attributes": {"NX_class": "NXdata"},
                        "children": {"x": {
                            "type": "soft_link",
                            "target_path": "/scan_1/sample/x"}}}}}}}
        overlay = BlissH5Map.stepOverlay(h5map)
        self.assertEqual(overlay["children"]["sample"]["children"]["x"], {
            "type": "step", "stream": "axis:roby", "attributes": {
                "units": "mm", "transformation_type": "translation",
                "vector": [1, 0, 0]}})
        self.assertEqual(overlay["children"]["data"]["children"]["x"], {
            "type": "step", "stream": "axis:roby", "link": True})

    def mode_overlay(self):
        """ overlay with attributes of STEP fields """
        return {"type": "group", "attributes": {}, "children": {
            "sample": {
                "type": "group", "attributes": {"NX_class": "NXsample"},
                "children": {
                    "x": {"type": "step", "stream": "axis:roby",
                          "attributes": {
                              "units": "mm",
                              "transformation_type": "translation"}},
                    "counts": {"type": "step", "stream": "nxsds:exp_c01",
                               "attributes": {"units": "counts",
                                              "long_name": "diode"}},
                    "label": {"type": "step", "stream": "nxsds:label",
                              "attributes": {"long_name": "labels"}},
                    "plain": {"type": "step", "stream": "axis:roby"}}},
            "data": {
                "type": "group", "attributes": {"NX_class": "NXdata"},
                "children": {"x": {"type": "step", "stream": "axis:roby",
                                   "link": True}}}}}

    def mode_mapping(self):
        """ BLISS-like h5map with an attribute of a stream dataset """
        mapping = bliss_mapping()
        instrument = mapping["children"]["12.1"]["children"]["instrument"]
        instrument["children"]["exp_c01"]["children"]["data"][
            "attributes"] = {"units": "cts"}
        return mapping

    def test_mode_target(self):
        mapping = self.mode_mapping()
        log = Log()
        self.assertEqual(BlissH5Map.addProfileLinks(
            mapping, self.mode_overlay(), log, mode="target"), 5)
        entry = mapping["children"]["12.1"]["children"]
        sample = entry["sample"]["children"]
        for name, target in [
                ("x", "/12.1/instrument/roby/value"),
                ("counts", "/12.1/instrument/exp_c01/data"),
                ("label", "/12.1/instrument/nxsds/label"),
                ("plain", "/12.1/instrument/roby/value")]:
            self.assertEqual(sample[name], {"type": "soft_link",
                                            "target_path": target})
        self.assertEqual(entry["data"]["children"]["x"]["target_path"],
                         "/12.1/instrument/roby/value")
        instrument = entry["instrument"]["children"]
        # attributes of the profile at the linked BLISS datasets
        self.assertEqual(instrument["roby"]["children"]["value"][
            "attributes"], {"units": "mm",
                            "transformation_type": "translation"})
        self.assertEqual(instrument["nxsds"]["children"]["label"][
            "attributes"], {"long_name": "labels"})
        # attributes of BLISS are kept and reported
        self.assertEqual(instrument["exp_c01"]["children"]["data"][
            "attributes"], {"units": "cts", "long_name": "diode"})
        self.assertEqual(len(log.warnings()), 1)
        self.assertTrue("/12.1/instrument/exp_c01/data@units"
                        in log.warnings()[0])

    def test_mode_dataset(self):
        mapping = self.mode_mapping()
        log = Log()
        self.assertEqual(BlissH5Map.addProfileLinks(
            mapping, self.mode_overlay(), log, mode="dataset"), 5)
        entry = mapping["children"]["12.1"]["children"]
        sample = entry["sample"]["children"]
        # datasets of the BLISS streams with attributes of the profile
        self.assertEqual(sample["x"], {
            "type": "dataset",
            "attributes": {"units": "mm",
                           "transformation_type": "translation"},
            "value": {"type": "stream", "stream": "axis:roby"}})
        self.assertEqual(sample["counts"], {
            "type": "dataset",
            "attributes": {"units": "counts", "long_name": "diode"},
            "value": {"type": "stream", "stream": "nxsds:exp_c01"}})
        # links without attributes, links of the profile
        self.assertEqual(sample["plain"]["type"], "soft_link")
        self.assertEqual(entry["data"]["children"]["x"]["type"],
                         "soft_link")
        instrument = entry["instrument"]["children"]
        self.assertEqual(instrument["roby"]["children"]["value"][
            "attributes"], {})
        self.assertEqual(instrument["exp_c01"]["children"]["data"][
            "attributes"], {"units": "cts"})
        # metadata datasets without streams are linked
        self.assertEqual(sample["label"]["type"], "soft_link")
        self.assertEqual(instrument["nxsds"]["children"]["label"][
            "attributes"], {"long_name": "labels"})
        self.assertEqual(log.warnings(), [])

    def test_mode_none(self):
        mapping = self.mode_mapping()
        self.assertEqual(BlissH5Map.addProfileLinks(
            mapping, self.mode_overlay(), Log(), mode="none"), 5)
        entry = mapping["children"]["12.1"]["children"]
        self.assertEqual(entry["sample"]["children"]["x"]["type"],
                         "soft_link")
        instrument = entry["instrument"]["children"]
        self.assertEqual(instrument["roby"]["children"]["value"][
            "attributes"], {})
        self.assertEqual(instrument["nxsds"]["children"]["label"][
            "attributes"], {})

    def test_mode_models(self):
        try:
            from blissdata import h5map
            h5map.Group.model_validate
        except Exception as e:
            self.skipTest(str(e))
        for mode in ["target", "dataset"]:
            mapping = h5map.Group.model_validate(self.mode_mapping())
            BlissH5Map.addProfileLinks(
                mapping, self.mode_overlay(), Log(),
                items=BlissH5Map.ModelItems(), mode=mode)
            dumped = mapping.model_dump(mode="json")
            entry = dumped["children"]["12.1"]["children"]
            roby = entry["instrument"]["children"]["roby"]["children"][
                "value"]
            x = entry["sample"]["children"]["x"]
            if mode == "target":
                self.assertEqual(x["type"], "soft_link")
                self.assertEqual(roby["attributes"]["transformation_type"],
                                 "translation")
            else:
                self.assertEqual(x["type"], "dataset")
                self.assertEqual(x["value"], {"type": "stream",
                                              "stream": "axis:roby"})
                self.assertEqual(x["attributes"]["units"], "mm")
                # BLISS datasets are not changed
                self.assertEqual(roby.get("attributes") or {}, {})
            # valid h5maps
            h5map.Group.model_validate(dumped)

    def test_hook_modes(self):
        hook = BlissH5Map.NXSH5MapHook(log=Log())
        fname = "/tmp/modes.h5"
        for mode, tp in [("dataset", "dataset"), ("target", "soft_link"),
                         (None, "soft_link")]:
            scan_info = {"filename": fname, "scan_nb": 12}
            if mode is None:
                hook.setOverlay(scan_info, self.mode_overlay())
            else:
                hook.setOverlay(scan_info, self.mode_overlay(), mode)
            mappings = hook.apply(
                scan_info, {fname: self.mode_mapping()}, end=True)
            entry = mappings[fname]["children"]["12.1"]["children"]
            self.assertEqual(entry["sample"]["children"]["x"]["type"], tp)
            self.assertEqual(hook.modes, {})

    def test_scan_meta_step_attributes(self):
        selector = ProfileSelector(profiles={"mg1": profile()})
        meta = NXSScanMeta(selector, profile="mg1", log=Log())
        # default
        self.assertEqual(meta.stepAttributes(), "target")
        selector.stepAttributes = "Dataset"
        self.assertEqual(meta.stepAttributes(), "dataset")
        selector.stepAttributes = "wrong"
        self.assertEqual(meta.stepAttributes(), "target")
        context = None if BLISS else fake_scan_meta()
        if context is not None:
            fake = context.__enter__()
        try:
            scanmeta = ScanMeta() if BLISS else fake.ScanMeta()
            meta.register(scanmeta, h5map=False, stepattributes="NONE")
            self.assertEqual(meta.stepAttributes(), "none")
            meta.unregister()
            self.assertEqual(meta.stepAttributes(), "target")
            with self.assertRaises(ValueError):
                meta.register(scanmeta, h5map=False, stepattributes="x")
            meta.unregister()
        finally:
            if context is not None:
                context.__exit__(None, None, None)

    def test_settings_step_attributes(self):
        from nxsrecconfig.Settings import Settings
        stg = Settings.__new__(Settings)
        stg._Settings__stepAttributes = "target"
        self.assertEqual(stg.stepAttributes, "target")
        stg.stepAttributes = " Dataset "
        self.assertEqual(stg.stepAttributes, "dataset")
        stg.stepAttributes = ""
        self.assertEqual(stg.stepAttributes, "target")
        with self.assertRaises(ValueError):
            stg.stepAttributes = "links"
        self.assertEqual(stg.stepAttributes, "target")
        try:
            from nxsrecconfig.NXSConfig import NXSRecSelectorClass
        except Exception as e:
            self.skipTest(str(e))
        prop = NXSRecSelectorClass.device_property_list["StepAttributes"]
        self.assertEqual(prop[2], ["target"])
        self.assertTrue("StepAttributes" in NXSRecSelectorClass.attr_list)


if __name__ == '__main__':
    unittest.main()
