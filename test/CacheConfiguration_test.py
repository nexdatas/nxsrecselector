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
# unittests for the cache components of writer configurations
#
import json
import unittest

from nxsrecconfig.Settings import Settings
from nxsrecconfig.StreamSet import StreamSet


class FakeConfigServer(object):
    """ configuration server with components stored in memory

    Storing or deleting non-internal components increases the revision
    like NXSConfigServer does.
    """

    def __init__(self, release="2.28.0"):
        self.release = release
        self.revision = 100
        self.cps = {}
        self.xmlstring = ""
        self.xmlcache = ""
        self.extralinkdatasources = "[]"
        self.stepdatasources = "[]"
        self.linkdatasources = "[]"
        self.created = []

    @property
    def version(self):
        return "%s.XCS.%s" % (self.release, self.revision)

    def internal(self, name):
        if Settings.internalRevisions(self.release):
            return name.startswith(
                ("__dynamic_component__", "__configuration_"))
        return False

    def storeComponent(self, name):
        if self.cps.get(name) != self.xmlstring and not self.internal(name):
            self.revision += 1
        self.cps[name] = self.xmlstring

    def deleteComponent(self, name):
        self.cps.pop(name, None)
        if not self.internal(name):
            self.revision += 1

    def components(self, names):
        return [self.cps[nm] for nm in names]

    def availableComponents(self):
        return list(self.cps.keys())

    def createConfiguration(self, names):
        self.created.append(list(names))
        merged = "".join(
            self.cps.get(nm, "<group name='%s'/>" % nm) for nm in names)
        self.xmlcache = \
            "<?xml version='1.0' encoding='utf-8'?>" \
            "<definition>%s</definition>" % merged
        self.xmlstring = self.xmlcache

    def createCache(self, names):
        xmlstring = self.xmlstring
        self.createConfiguration(names)
        self.xmlstring = xmlstring


class FakeSelector(object):

    def __init__(self, config, mntgrp="mg01"):
        self.config = config
        self.mntgrp = mntgrp
        self.profile = {
            "ComponentSelection": "{}",
            "ComponentPreselection": "{}",
            "DataSourceSelection": "{}",
            "ConfigVariables": "{}",
        }

    def __getitem__(self, key):
        if key == "MntGrp":
            return self.mntgrp
        return self.profile[key]

    def setConfigInstance(self):
        return self.config

    def configCommand(self, command, *var):
        return getattr(self.config, command)(*var)


class FakeProfileManager(object):
    writeallmotorpositions = False

    def __init__(self, selector=None):
        self.selector = selector
        self.calls = 0

    def dataSources(self):
        """ selected datasources of the fake selector profile """
        self.calls += 1
        dss = json.loads(self.selector["DataSourceSelection"])
        return sorted(ds for ds, sel in dss.items() if sel)


class CacheSettings(Settings):
    """ settings with fake selector and profile manager
    """

    def __init__(self, config, components):
        # Settings.__init__ requires a door and a macro server
        self.cacheConfiguration = True
        self._Settings__cached = {}
        self._Settings__validated = None
        self._Settings__cachedSources = {}
        self._streams = StreamSet(None)
        self._Settings__selector = FakeSelector(config)
        self._Settings__profileManager = FakeProfileManager(
            self._Settings__selector)
        self.selected = list(components)

    @property
    def components(self):
        return list(self.selected)


class CacheConfigurationTest(unittest.TestCase):

    def setUp(self):
        self.cs = FakeConfigServer()
        self.cs.xmlstring = "<definition><group name='slit1'/></definition>"
        self.cs.storeComponent("slit1")
        self.cs.xmlstring = "<definition><group name='slit2'/></definition>"
        self.cs.storeComponent("slit2")
        self.cpnm = "__configuration_mg01__"

    def test_cache_key_comment(self):
        xml = "<?xml version='1.0' encoding='utf-8'?><definition/>"
        kxml = Settings.addCacheKey(xml, "rev=12;sel=abc")
        self.assertTrue(kxml.startswith(
            "<?xml version='1.0' encoding='utf-8'?>\n"
            "<!-- nxsrecselector-cache-key: rev=12;sel=abc -->\n"))
        self.assertTrue(kxml.endswith("<definition/>"))
        self.assertEqual(Settings.cacheKey(kxml), "rev=12;sel=abc")
        kxml = Settings.addCacheKey("<definition/>", "rev=1;sel=x")
        self.assertEqual(Settings.cacheKey(kxml), "rev=1;sel=x")
        self.assertEqual(Settings.cacheKey(xml), None)
        self.assertEqual(Settings.cacheKey(""), None)
        self.assertEqual(Settings.cacheKey(None), None)

    def test_cache_key_dropped_by_parser(self):
        from lxml import etree
        xml = Settings.addCacheKey(
            "<?xml version='1.0' encoding='utf-8'?>"
            "<definition><group/></definition>", "rev=1;sel=x")
        root = etree.fromstring(bytes(xml, "UTF-8"))
        self.assertEqual(
            etree.tostring(root, encoding='unicode'),
            "<definition><group/></definition>")

    def test_no_cache(self):
        st = CacheSettings(self.cs, ["slit1", "slit2"])
        self.assertEqual(st.cacheComponent, "")
        st.cacheConfiguration = False
        st.createWriterConfiguration([])
        self.assertTrue(self.cpnm not in self.cs.cps)
        self.assertEqual(st.cacheComponent, "")

    def test_create_and_use(self):
        st = CacheSettings(self.cs, ["slit1", "slit2"])
        rev = self.cs.revision
        st.createWriterConfiguration([])
        self.assertTrue(self.cpnm in self.cs.cps)
        self.assertTrue(Settings.cacheKey(self.cs.cps[self.cpnm]))
        # storing the cache does not change the revision
        self.assertEqual(self.cs.revision, rev)
        self.assertEqual(st.cacheComponent, self.cpnm)
        # xmlstring is restored to the configuration
        self.assertTrue("nxsrecselector-cache-key" not in self.cs.xmlstring)

    def test_cache_writer_configuration(self):
        st = CacheSettings(self.cs, ["slit1"])
        st.cacheWriterConfiguration([])
        self.assertEqual(st.cacheComponent, self.cpnm)

    def test_survives_restart(self):
        st = CacheSettings(self.cs, ["slit1", "slit2"])
        st.createWriterConfiguration([])
        # a new server instance without the in-memory state
        st2 = CacheSettings(self.cs, ["slit1", "slit2"])
        self.assertEqual(st2.cacheComponent, self.cpnm)

    def test_scan_with_dynamic_component(self):
        st = CacheSettings(self.cs, ["slit1", "slit2"])
        st.createWriterConfiguration([])
        # a scan stores the dynamic component and creates
        # the configuration from the cache
        self.cs.xmlstring = "<definition><group name='dyn'/></definition>"
        self.cs.storeComponent("__dynamic_component__")
        self.assertEqual(st.cacheComponent, self.cpnm)
        st.createWriterConfiguration([self.cpnm, "__dynamic_component__"])
        self.cs.deleteComponent("__dynamic_component__")
        self.assertEqual(st.cacheComponent, self.cpnm)

    def test_invalid_after_component_change(self):
        st = CacheSettings(self.cs, ["slit1", "slit2"])
        st.createWriterConfiguration([])
        self.assertEqual(st.cacheComponent, self.cpnm)
        self.cs.xmlstring = "<definition><group name='new'/></definition>"
        self.cs.storeComponent("slit1")
        self.assertEqual(st.cacheComponent, "")
        # the next configuration renews the cache
        st.createWriterConfiguration([])
        self.assertEqual(st.cacheComponent, self.cpnm)

    def test_invalid_after_selection_change(self):
        st = CacheSettings(self.cs, ["slit1", "slit2"])
        st.createWriterConfiguration([])
        self.assertEqual(st.cacheComponent, self.cpnm)
        st.selected = ["slit1"]
        self.assertEqual(st.cacheComponent, "")
        st.selected = ["slit2", "slit1", "slit1"]
        self.assertEqual(st.cacheComponent, self.cpnm)

    def test_invalid_without_key(self):
        st = CacheSettings(self.cs, ["slit1", "slit2"])
        # a cache stored by an older version
        self.cs.xmlstring = "<definition><group name='old'/></definition>"
        self.cs.storeComponent(self.cpnm)
        self.assertEqual(st.cacheComponent, "")

    def test_other_measurement_group(self):
        st = CacheSettings(self.cs, ["slit1", "slit2"])
        st.createWriterConfiguration([])
        st._Settings__selector.mntgrp = "mg02"
        self.assertEqual(st.cacheComponent, "")

    def test_clear_cache(self):
        st = CacheSettings(self.cs, ["slit1", "slit2"])
        st.createWriterConfiguration([])
        rev = self.cs.revision
        st.clearCache()
        self.assertTrue(self.cpnm not in self.cs.cps)
        self.assertTrue("slit1" in self.cs.cps)
        self.assertEqual(self.cs.revision, rev)
        self.assertEqual(st.cacheComponent, "")

    def test_internal_revisions(self):
        self.assertTrue(Settings.internalRevisions("2.28.0.XCS.12"))
        self.assertTrue(Settings.internalRevisions("2.30.1"))
        self.assertTrue(Settings.internalRevisions("3.0.0.XCS.1"))
        self.assertFalse(Settings.internalRevisions("2.27.1.XCS.12"))
        self.assertFalse(Settings.internalRevisions("1.99.0"))
        self.assertFalse(Settings.internalRevisions("XCS"))
        self.assertFalse(Settings.internalRevisions(""))
        self.assertFalse(Settings.internalRevisions(None))

    def test_old_config_server(self):
        # older configuration servers change the revision with every
        # dynamic component, the cache is used as long as the server runs
        cs = FakeConfigServer("2.27.1")
        cs.cps = dict(self.cs.cps)
        st = CacheSettings(cs, ["slit1", "slit2"])
        self.assertEqual(st.cacheComponent, "")
        st.createWriterConfiguration([])
        self.assertEqual(st.cacheComponent, self.cpnm)
        cs.xmlstring = "<definition><group name='dyn'/></definition>"
        cs.storeComponent("__dynamic_component__")
        st.createWriterConfiguration([self.cpnm, "__dynamic_component__"])
        cs.deleteComponent("__dynamic_component__")
        self.assertEqual(st.cacheComponent, self.cpnm)
        # not after a restart
        self.assertEqual(
            CacheSettings(cs, ["slit1", "slit2"]).cacheComponent, "")
        st.clearCache()
        self.assertEqual(st.cacheComponent, "")

    def test_broken_config_server(self):
        st = CacheSettings(self.cs, ["slit1", "slit2"])
        st.createWriterConfiguration([])

        def broken(names):
            raise Exception("broken")
        self.cs.components = broken
        self.assertEqual(st.cacheComponent, "")

    def select(self, st, **selection):
        """ sets the datasource selection of the fake selector profile """
        st._Settings__selector.profile["DataSourceSelection"] = \
            json.dumps(selection)

    def test_selected_datasources_after_selection_change(self):
        st = CacheSettings(self.cs, ["slit1"])
        self.select(st, ct01=True)
        st.createWriterConfiguration([])
        self.assertEqual(st.selectedDataSources(), ["ct01"])
        # e.g. a ProfileConfiguration written by another client
        self.select(st, ct01=True, ct02=True)
        self.assertEqual(st.selectedDataSources(), ["ct01", "ct02"])
        self.select(st, ct01=False, ct02=True)
        self.assertEqual(st.selectedDataSources(), ["ct02"])

    def test_selected_datasources_after_component_change(self):
        st = CacheSettings(self.cs, ["slit1"])
        self.select(st, ct01=True)
        st.createWriterConfiguration([])
        pm = st._Settings__profileManager
        st.selectedDataSources()
        calls = pm.calls
        # datasources of the components may change with a new revision
        self.cs.xmlstring = "<definition><group name='new'/></definition>"
        self.cs.storeComponent("slit1")
        st.selectedDataSources()
        self.assertEqual(pm.calls, calls + 1)

    def test_selected_datasources_cached(self):
        st = CacheSettings(self.cs, ["slit1"])
        self.select(st, ct01=True)
        st.createWriterConfiguration([])
        pm = st._Settings__profileManager
        self.assertEqual(st.selectedDataSources(), ["ct01"])
        calls = pm.calls
        for _ in range(3):
            self.assertEqual(st.selectedDataSources(), ["ct01"])
        self.assertEqual(pm.calls, calls)
        # the cached list cannot be changed by the caller
        st.selectedDataSources().append("ct09")
        self.assertEqual(st.selectedDataSources(), ["ct01"])

    def test_selected_datasources_without_cache(self):
        st = CacheSettings(self.cs, ["slit1"])
        self.select(st, ct01=True)
        pm = st._Settings__profileManager
        self.assertEqual(st.selectedDataSources(), ["ct01"])
        self.assertEqual(st.selectedDataSources(), ["ct01"])
        self.assertEqual(pm.calls, 2)

    def describe(self, st):
        """ counts the descriptions made by the Describer """
        import nxsrecconfig.Settings as settings
        counter = {"calls": 0}

        class Describer(object):
            def __init__(self, config):
                pass

            def components(self, cps, *args):
                counter["calls"] += 1
                return [{"cpname": cp} for cp in cps]

        original = settings.Describer
        settings.Describer = Describer
        self.addCleanup(setattr, settings, "Describer", original)
        return counter

    def test_component_sources_of_validated_cache(self):
        st = CacheSettings(self.cs, ["slit1"])
        st.createWriterConfiguration([])
        counter = self.describe(st)
        # a scan validates the cache component, then describes it
        for _ in range(3):
            self.assertEqual(st.cacheComponent, self.cpnm)
            st.componentSources([self.cpnm])
        self.assertEqual(counter["calls"], 1)

    def test_component_sources_without_validation(self):
        st = CacheSettings(self.cs, ["slit1"])
        st.createWriterConfiguration([])
        counter = self.describe(st)
        self.assertEqual(st.cacheComponent, self.cpnm)
        st.componentSources([self.cpnm])
        # e.g. a client asking without a validation of the cache component
        st.componentSources([self.cpnm])
        st.componentSources([self.cpnm])
        self.assertEqual(counter["calls"], 3)

    def test_component_sources_after_change(self):
        st = CacheSettings(self.cs, ["slit1"])
        st.createWriterConfiguration([])
        counter = self.describe(st)
        self.assertEqual(st.cacheComponent, self.cpnm)
        st.componentSources([self.cpnm])
        # a changed component invalidates the cache and its description
        self.cs.xmlstring = "<definition><group name='new'/></definition>"
        self.cs.storeComponent("slit1")
        st.createWriterConfiguration([])
        self.assertEqual(st.cacheComponent, self.cpnm)
        st.componentSources([self.cpnm])
        self.assertEqual(counter["calls"], 2)
        # other variables of the configuration are described again
        st._Settings__selector.profile["ConfigVariables"] = '{"a": 1}'
        self.assertEqual(st.cacheComponent, self.cpnm)
        st.componentSources([self.cpnm])
        self.assertEqual(counter["calls"], 3)

    def test_component_sources_after_failed_validation(self):
        st = CacheSettings(self.cs, ["slit1"])
        st.createWriterConfiguration([])
        counter = self.describe(st)
        self.assertEqual(st.cacheComponent, self.cpnm)
        st.componentSources([self.cpnm])
        # a validation which is not used, e.g. by a client reading the cache
        # component, followed by a failed validation
        self.assertEqual(st.cacheComponent, self.cpnm)
        st.selected = ["slit2"]
        self.assertEqual(st.cacheComponent, "")
        st.selected = ["slit1"]
        st.componentSources([self.cpnm])
        self.assertEqual(counter["calls"], 2)

    def test_component_sources_changed_after_validation(self):
        st = CacheSettings(self.cs, ["slit1"])
        st.createWriterConfiguration([])
        counter = self.describe(st)
        self.assertEqual(st.cacheComponent, self.cpnm)
        st.componentSources([self.cpnm])
        self.assertEqual(st.cacheComponent, self.cpnm)
        # a component changes between the validation and its use
        self.cs.xmlstring = "<definition><group name='new'/></definition>"
        self.cs.storeComponent("slit1")
        st.componentSources([self.cpnm])
        self.assertEqual(counter["calls"], 2)


if __name__ == '__main__':
    unittest.main()
