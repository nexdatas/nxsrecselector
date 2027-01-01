#!/usr/bin/env python
#   This file is part of nxsrecconfig - NeXus Sardana Recorder Settings
#
#    Copyright (C) 2014-2017 DESY, Jan Kotanski <jkotan@mail.desy.de>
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

"""  NeXus Sardana Recorder Settings implementation """

import json
import gc
import hashlib
import re
import xml.etree.ElementTree as et
from lxml.etree import XMLParser
# from lxml import etree
import weakref

try:
    import tango
except Exception:
    import PyTango as tango

from .Describer import Describer
from .DynamicComponent import DynamicComponent
from .Utils import (
    Utils, TangoUtils, PoolUtils, PYTG_BUG_213, STEP_ATTRIBUTES)
from .ProfileManager import ProfileManager
from .Selector import Selector
from .Release import __version__
from .Backends import createBackend
from .StreamSet import StreamSet
from . import TangoHosts


class Settings(object):

    """ NeXus Sardana Recorder settings
    """

    def __init__(self, server=None, numberofthreads=None,
                 defaultnexuspath=None,
                 defaulttimezone=None, defaultmntgrp=None,
                 syncsnapshot=False,
                 writepoolmotorpositions=False,
                 writeallmotorpositions=False,
                 defaultnexustype=None,
                 defaultudatapath=None,
                 globaluserdata=False,
                 cacheconfiguration=False,
                 syncmntgrp=False,
                 checkdescription=True,
                 backend=None
                 ):
        """ contructor

        :param server: NXSRecSelector server
        :type server: :class:`nxsrecconfig.NXSConfig.NXSRecSelector`
        :param numberofthreads: number of threads used to check device state
        :type numberofthreads: :obj:`str`
        :param defaultnexuspath:  default dynamic component path
        :type defaultnexuspath: :obj:`str`
        :param syncsnapshot: preselection merges current ScanSnapshot
        :type syncsnapshot: :obj:`bool`
        :param writepoolmotorpositions: add dynamic components
                                        for all pool motor positions
        :type writepoolmotorpositions: :obj:`bool`
        :param defaultnexustype:  default dynamic component nexus type
        :type defaultnexustype: :obj:`str`
        :param defaultudatapath:  default user data dynamic component path
        :type defaultudatapath: :obj:`str`
        :param globaluserdata: global user data flag
        :type globaluserdata: :obj:`bool`
        :param cacheconfiguration: cache writer configuration in configServer
        :type cacheconfiguration: :obj:`bool`
        :param syncmntgrp: selection merges current Measurement Group
        :type syncmntgrp: :obj:`bool`
        :param checkdescription: apply checks for preselected components
        :type checkdescription: :obj:`bool`
        :param backend: scan backend name, i.e. ``sardana``, ``bliss``
                        or ``null``, ``sardana`` if None
        :type backend: :obj:`str`
        """
        #: (:class:`nxsrecconfig.NXSConfig.NXSRecSelector`) Tango server
        self.__server = server
        #: (:obj:`int`) number of threads
        self.numberOfThreads = numberofthreads or 20

        #: (:class:`StreamSet` or :class:`tango.LatestDeviceImpl`) stream set
        self._streams = StreamSet(weakref.ref(server) if server else None)

        #: (:obj:`str`) default NeXus path
        self.defaultNeXusPath = defaultnexuspath or \
            "/$var.entryname#'scan'$var.serialno:NXentry/" \
            "instrument:NXinstrument/collection"

        #: (:obj:`str`) default NeXus path
        self.defaultUserDataPath = defaultudatapath or \
            "/$var.entryname#'scan'$var.serialno:NXentry/" \
            "user_data:NXparameters"

        #: (:obj:`str`) default NeXus type
        self.defaultNeXusType = defaultnexustype or "NX_CHAR"

        #: (:obj:`list` <:obj:`str`>) default CanFail DataSources
        self.defaultCanFailDataSources = []

        #: (:obj:`str`) default time zone
        self.defaultTimeZone = defaulttimezone or "Europe/Berlin"

        #: (:obj:`str`) default measurement group
        self.defaultMntGrp = defaultmntgrp or "nxsmntgrp"

        #: (:obj:`bool`) preselection merges current ScanSnapshot
        self.syncSnapshot = syncsnapshot
        #: (:obj:`bool`) selection merges current Measurement Group
        self.syncMntGrp = syncmntgrp
        #: (:obj:`bool`) cache writer configuration in configServer
        self.cacheConfiguration = cacheconfiguration
        #: (:obj:`dict` <:obj:`str`, `any`>) cached component names
        self.__cached = {}
        #: ((:obj:`str`, :obj:`str`)) cache component and its key
        #:    validated by cacheComponent, used once by componentSources
        self.__validated = None
        #: (:obj:`dict` <:obj:`str`, (:obj:`tuple`, :obj:`str`)>)
        #:    datasource descriptions of cache components by their keys
        self.__cachedSources = {}
        #: (:obj:`bool`) global user data flag
        self.globalUserData = globaluserdata
        #: (:obj:`str`) global user data json dict
        self.__guserdata = None
        #: (:obj:`bool`) reset Door when it is invalid
        self.resetInvalidDoor = True
        #: (:obj:`bool`) merge profiles to available measurement groups
        self.mergeProfilesToMntGrps = False
        #: (:obj:`bool`) add dynamic components for pool motor positions
        #:               without any component
        self.writepoolmotorpositions = writepoolmotorpositions
        #: (:obj:`bool`) add dynamic components for all pool motor positions
        self.writeallmotorpositions = writeallmotorpositions
        if PYTG_BUG_213:
            self._streams.error(
                "Settings::Settings() - "
                "Reading/Writinh Encoded Attributes for python3 and "
                "tango < 9.2.5"
                " is not supported ")

        #: (:class:`nxsrecconfg.ScanBackend.ScanBackend`) \
        #:     configuration selection
        self.__msp = createBackend(backend, self.numberOfThreads)

        #: (:obj:`str`) mode of attributes of STEP fields in h5maps
        #:     of BLISS scans
        self.__stepAttributes = STEP_ATTRIBUTES[0]

        #: (:obj:`bool`) store value references of channels to HDF5
        #:     datasets as virtual datasets of the referenced frames
        #:     by default, i.e. if the value_ref_vds channel property
        #:     is not set
        self.valueRefVDS = True

        #: (:class:`nxsrecconfg.Selector.Selector`) \
        #:   configuration selector
        self.__selector = Selector(
            self.__msp, self.version, self.defaultNeXusPath,
            self.defaultTimeZone, self.defaultMntGrp)

        #: (:class:`nxsrecconfg.ProfileManager.ProfileManager) \
        #: profile
        self.__profileManager = ProfileManager(
            self.__selector,
            syncsnapshot=syncsnapshot,
            writepoolmotorpositions=writepoolmotorpositions,
            writeallmotorpositions=writeallmotorpositions,
            syncmntgrp=syncmntgrp,
            checkdescription=checkdescription
        )

        #: (:obj:`str`) configuration file
        self.profileFile = '/tmp/nxsrecconfig.cfg'

        #: (:class:`tango.Database`) tango database
        self.__db = tango.Database()

        #:  (:obj:`list` <:obj:`str`>) muted channel filters
        self.mutedChannelFilters = ["*tip551*"]
        #: (:obj:`str`) default device groups
        self.__defaultDeviceGroups = \
            '{"timer": ["*exp_t*"], "dac": ["*exp_dac*"], ' \
            + '"counter": ["*exp_c*"], "mca": ["*exp_mca*"], ' \
            + '"adc": ["*exp_adc*"], "motor": ["*exp_mot*"]}'

        #: (:obj:`str`) device groups
        self.__deviceGroups = Utils.tostr(self.__defaultDeviceGroups)
        #: (:obj:`list` <:obj:`str`>) administator data
        self.adminDataNames = []

        self.__setupSelection()

    def __setupSelection(self):
        """ sets up the current selection from ActiveMntGrp
        """
        if not self.__server:
            self.fetchProfile()
        try:
            ms = self.__selector.getMacroServer()
            amntgrp = self.__msp.getEnv('ActiveMntGrp', ms)
            if amntgrp:
                self.__selector["MntGrp"] = amntgrp
            else:
                avsel = self.availableProfiles()
                if avsel and avsel[0]:
                    self.__selector["MntGrp"] = avsel[0]
            self.syncProfile()
        except Exception:
            import sys
            import traceback
            info = sys.exc_info()
            message = Utils.tostr(info[1].__str__()) + "\n " + (" ").join(
                traceback.format_tb(sys.exc_info()[2]))
            self._streams.error("Error in fetching profile: %s"
                                % self.__selector["MntGrp"])
            self._streams.error(Utils.tostr(message))

    def value(self, name):
        """ provides values of the required variable

        :param name: name of the required variable
        :type name: :obj:`str`
        :returns: values of the required variable
        :rtype: `any`
        """
        vl = ''
        if name in self.__selector.keys():
            vl = self.__selector[name]
            if isinstance(vl, str):
                vl = Utils.tostr(vl)
        return vl

    def names(self):
        """ provides names of variables

        :returns:  all names of variables
        :rtypes: :obj:`list` <:obj:`str`>
        """
        return list(self.__selector.keys())

    def __version(self):
        """ provides server version

        :returns: server version
        :rtype: :obj:`str`
        """
        return __version__

    #: (:obj:`str`) server version
    version = property(
        __version,
        doc='server version')

    def __cachecpname(self, mg=None):
        """ provides cache component name

        :returns: provides cache component name
        :rtype: :obj:`str`
        """
        if mg is None:
            mg = self.__getMntGrp()
        return "__configuration_%s__" % mg

    def __cachecomponent(self):
        """ provides cache component name if available

        The cache component is used only if its key, i.e. the revision
        of the configuration server and the selected components,
        matches the current one, so it survives restarts of the server
        and is not used after components or datasources were changed.

        :returns: provides cache component name if available
        :rtype: :obj:`str`
        """
        cp = ""
        self.__validated = None
        if self.cacheConfiguration:
            cpnm = self.__cachecpname()
            try:
                if cpnm in self.availableComponents():
                    configdevice = self.__selector.setConfigInstance()
                    if not self.internalRevisions(configdevice.version):
                        # older configuration servers change the revision
                        # with every dynamic component
                        if cpnm in self.__cached.keys():
                            cp = cpnm
                    else:
                        xmls = TangoUtils.command(
                            configdevice, "components", [cpnm])
                        key = self.__currentCacheKey(configdevice)
                        if xmls and self.cacheKey(xmls[0]) == key:
                            cp = cpnm
                            self.__validated = (cpnm, key)
            except Exception as e:
                self._streams.debug(
                    "cacheComponent: %s cannot be validated: %s"
                    % (cpnm, str(e)))
        return cp

    #: (:obj:`str`) start of the cache key comment
    CACHE_KEY_TAG = "nxsrecselector-cache-key:"

    #: (:obj:`tuple` <:obj:`int`>) configuration server version which
    #:    does not change the revision for dynamic and cache components
    INTERNAL_REVISIONS_VERSION = (2, 28)

    @classmethod
    def internalRevisions(cls, version):
        """ checks if the configuration server keeps its revision
        for dynamic and cache components

        :param version: configuration server version,
                        e.g. ``2.28.0.XCS.1234``
        :type version: :obj:`str`
        :returns: if the cache key can contain the revision
        :rtype: :obj:`bool`
        """
        try:
            major, minor = [
                int(vr) for vr in Utils.tostr(version).split(".")[:2]]
        except Exception:
            return False
        return (major, minor) >= cls.INTERNAL_REVISIONS_VERSION

    def __currentCacheKey(self, nexusconfig_device=None):
        """ provides the key of the cache component for the current state

        :param nexusconfig_device: configuration server
        :type nexusconfig_device: :class:`tango.DeviceProxy` \
             or :class:`nxsconfigserver.XMLConfigurator.XMLConfigurator`
        :returns: key with the configuration revision
                  and the hash of the selected components
        :rtype: :obj:`str`
        """
        if nexusconfig_device is None:
            nexusconfig_device = self.__selector.setConfigInstance()
        revision = Utils.tostr(nexusconfig_device.version).split(".")[-1]
        components = json.dumps(sorted(set(self.components)))
        selection = hashlib.sha1(components.encode("utf-8")).hexdigest()
        return "rev=%s;sel=%s" % (revision, selection)

    @classmethod
    def cacheKey(cls, xml):
        """ reads the key of the cache component

        :param xml: cache component xml
        :type xml: :obj:`str`
        :returns: cache key or None
        :rtype: :obj:`str`
        """
        if not xml:
            return None
        found = re.search(
            r"<!--\s*%s\s*(\S+)\s*-->" % re.escape(cls.CACHE_KEY_TAG),
            Utils.tostr(xml)[:1024])
        return found.group(1) if found else None

    @classmethod
    def addCacheKey(cls, xml, key):
        """ adds the key comment to the cache component xml

        The comment is placed before the root element, so it is dropped
        when the components are merged.

        :param xml: cache component xml
        :type xml: :obj:`str`
        :param key: cache key
        :type key: :obj:`str`
        :returns: cache component xml with the key
        :rtype: :obj:`str`
        """
        xml = Utils.tostr(xml)
        comment = "<!-- %s %s -->" % (cls.CACHE_KEY_TAG, key)
        if xml.startswith("<?xml"):
            end = xml.find("?>") + 2
            return xml[:end] + "\n" + comment + "\n" + xml[end:].lstrip()
        return comment + "\n" + xml

    def __storeCache(self, nexusconfig_device, mxml, cpnm):
        """ stores the cache component with its key

        :param nexusconfig_device: configuration server
        :type nexusconfig_device: :class:`tango.DeviceProxy` \
             or :class:`nxsconfigserver.XMLConfigurator.XMLConfigurator`
        :param mxml: cache component xml
        :type mxml: :obj:`str`
        :param cpnm: cache component name
        :type cpnm: :obj:`str`
        """
        nexusconfig_device.xmlstring = self.addCacheKey(
            mxml, self.__currentCacheKey(nexusconfig_device))
        nexusconfig_device.storeComponent(cpnm)

    #: (:obj:`str`) server version
    cacheComponent = property(
        __cachecomponent,
        doc='cache compoent name')

# read-only variables

    def administratorDataNames(self):
        """ provides administrator data names

        :returns: list of provides administrator data names
        :rtype: :obj:`list` <:obj:`str`>
        """
        return list(self.adminDataNames)

    def selectedComponents(self):
        """ provides user selected components

        :returns: list of available selected components
        :rtype: :obj:`list` <:obj:`str`>
        """
        return self.__profileManager.components()

    def __components(self):
        """ provides all configuration components

        :returns: list of available selected components
        :rtype: :obj:`list` <:obj:`str`>
        """
        return list(set(self.selectedComponents()) |
                    set(self.preselectedComponents()) |
                    set(self.mandatoryComponents()))

    #: (:obj:`list` <:obj:`str`>) provides selected components
    components = property(
        __components,
        doc='provides selected components')

    def preselectedComponents(self):
        """ provides preselected components

        :returns: list of available preselected components
        :rtype: :obj:`list` <:obj:`str`>
        """
        return self.__profileManager.preselectedComponents()

    def __getDescriptionErrors(self):
        """ provides description component errors

        :returns: list of available description component errors
        :rtype: :obj:`list` <:obj:`str`>
        """
        return self.__selector.descErrors

    #: (:obj:`list` <:obj:`str`>) provides preselected components
    descriptionErrors = property(__getDescriptionErrors,
                                 doc='provides description component errors')

    def __selectionKey(self):
        """ provides the key of the cached selected datasources

        The selected datasources depend on the datasource selection and
        on the datasources of the selected components, so the key contains
        the selections and the revision of the configuration server.

        :returns: key of the current selection
        :rtype: :obj:`tuple` <:obj:`str`>
        """
        try:
            revision = Utils.tostr(
                self.__selector.setConfigInstance().version).split(".")[-1]
        except Exception as e:
            self._streams.debug(
                "selectedDataSources: revision cannot be read: %s" % str(e))
            revision = None
        return (revision,
                Utils.tostr(self.__selector["ComponentSelection"]),
                Utils.tostr(self.__selector["ComponentPreselection"]),
                Utils.tostr(self.__selector["DataSourceSelection"]))

    def selectedDataSources(self):
        """ provides selected datasources

        With the cache configuration the datasources are cached until
        the selection or the configuration server revision changes.

        :returns: list of available selected datasources
        """
        cpnm = self.__cachecpname()
        if cpnm not in self.__cached.keys():
            return self.__profileManager.dataSources()
        key = self.__selectionKey()
        cached = self.__cached[cpnm]
        if cached is None or key[0] is None or cached[0] != key:
            cached = (key, self.__profileManager.dataSources())
            self.__cached[cpnm] = cached
        return list(cached[1])

    def preselectedDataSources(self):
        """ provides preselected datasources

        :returns: list of available preselected datasources
        :rtype: :obj:`list` <:obj:`str`>
        """
        return self.__profileManager.preselectedDataSources()

    def __dataSources(self):
        """ provides all selected data sources

        :returns: all selected data sources
        :rtype: :obj:`list` <:obj:`str`>
        """
        return list(
            set(self.selectedDataSources()) |
            set(self.componentDataSources())
        )

    #: (:obj:`list` <:obj:`str`>) provides all selected data sources
    dataSources = property(
        __dataSources,
        doc=' provides selected data sources')

    def componentDataSources(self):
        """ provides a list of profile component DataSources

        :returns: list of profile component datasources
        :rtype: :obj:`list` <:obj:`str`>
        """
        return self.__profileManager.componentDataSources()

# read-write variables

    def __getDefaultPreselectedComponents(self):
        """ get method for defaultPreselectedComponents attribute

        :returns: list of components
        :rtype: :obj:`list` <:obj:`str`>
        """
        return self.__profileManager.defaultPreselectedComponents

    def __setDefaultPreselectedComponents(self, components):
        """ set method for defaultPreselectedComponents attribute

        :param components: list of components
        :type components: :obj:`list` <:obj:`str`>
        """
        self.__profileManager.defaultPreselectedComponents = components

    #: (:obj:`list` <:obj:`str`>) default PreselectedComponents
    defaultPreselectedComponents = property(
        __getDefaultPreselectedComponents,
        __setDefaultPreselectedComponents,
        doc='default Preselected components')

    def __getTangoSourceErrorStates(self):
        """ get method for tangoSourceErrorStates attribute

        :returns: list of state
        :rtype: :obj:`list` <:obj:`str`>
        """
        return self.__msp.tangoSourceErrorStates

    def __setTangoSourceErrorStates(self, states):
        """ set method for tangoSourceErrorStates attribute

        :param states: list of states
        :type states: :obj:`list` <:obj:`str`>
        """
        self.__msp.tangoSourceErrorStates = [st for st in states if st]

    #: (:obj:`list` <:obj:`str`>) tango source fault state
    tangoSourceErrorStates = property(
        __getTangoSourceErrorStates,
        __setTangoSourceErrorStates,
        doc='tango sources error states')

    def __getTangoSourceWarningStates(self):
        """ get method for tangoSourceWarningStates attribute

        :returns: list of state
        :rtype: :obj:`list` <:obj:`str`>
        """
        return self.__msp.tangoSourceWarningStates

    def __setTangoSourceWarningStates(self, states):
        """ set method for tangoSourceWarningStates attribute

        :param states: list of states
        :type states: :obj:`list` <:obj:`str`>
        """
        self.__msp.tangoSourceWarningStates = [st for st in states if st]

    #: (:obj:`list` <:obj:`str`>) tango source alarm state
    tangoSourceWarningStates = property(
        __getTangoSourceWarningStates,
        __setTangoSourceWarningStates,
        doc='tango sources warning states')

    def __getClientRecordKeys(self):
        """ get method for clientRecordKeys attribute

        :returns: list of components
        :rtype: :obj:`list` <:obj:`str`>
        """
        return self.__profileManager.clientRecordKeys

    def __setClientRecordKeys(self, components):
        """ set method for clientRecordKeys attribute

        :param components: list of components
        :type components: :obj:`list` <:obj:`str`>
        """
        self.__profileManager.clientRecordKeys = components

    #: (:obj:`list` <:obj:`str`>) client record keys
    clientRecordKeys = property(
        __getClientRecordKeys,
        __setClientRecordKeys,
        doc='clientRecordKeys')

    def __getTimerFilters(self):
        """ get method for  timeFilters attribute

        :returns: list of timer filters
        :rtype: :obj:`list` <:obj:`str`>
        """
        return self.__profileManager.timerFilters

    def __setTimerFilters(self, filters):
        """ set method for timeFilters attribute

        :param filters: list of filters
        :type filters: :obj:`list` <:obj:`str`>
        """
        self.__profileManager.timerFilters = filters

    #: (:obj:`list` <:obj:`str`>) timer filters
    timerFilters = property(
        __getTimerFilters,
        __setTimerFilters,
        doc='timer filters')

    def __getSyncPoolDataSources(self):
        """ get method for syncPoolDataSources attribute

        :returns: if datasources removed from pools are removed
                  from the profile
        :rtype: :obj:`bool`
        """
        return self.__profileManager.syncPoolDataSources

    def __setSyncPoolDataSources(self, flag):
        """ set method for syncPoolDataSources attribute

        :param flag: if datasources removed from pools are removed
                     from the profile
        :type flag: :obj:`bool`
        """
        self.__profileManager.syncPoolDataSources = bool(flag)

    #: (:obj:`bool`) remove datasources removed from pools from the profile
    syncPoolDataSources = property(
        __getSyncPoolDataSources,
        __setSyncPoolDataSources,
        doc='remove datasources removed from pools from the profile')

    def __getMutedPreScanAttrFilters(self):
        """ get method for  timeFilters attribute

        :returns: list of timer filters
        :rtype: :obj:`list` <:obj:`str`>
        """
        return self.__profileManager.mutedPreScanAttrFilters

    def __setMutedPreScanAttrFilters(self, filters):
        """ set method for timeFilters attribute

        :param filters: list of filters
        :type filters: :obj:`list` <:obj:`str`>
        """
        self.__profileManager.mutedPreScanAttrFilters = filters

    #: (:obj:`list` <:obj:`str`>) muted prescan attribute filters
    mutedPreScanAttrFilters = property(
        __getMutedPreScanAttrFilters,
        __setMutedPreScanAttrFilters,
        doc='muted prescan attribute filters')

    def __getMutedMotorFilters(self):
        """ get method for  MutedMotorFilters attribute

        :returns: list of timer filters
        :rtype: :obj:`list` <:obj:`str`>
        """
        return self.__profileManager.mutedMotorFilters

    def __setMutedMotorFilters(self, filters):
        """ set method for MutedMotorFilters attribute

        :param filters: list of filters
        :type filters: :obj:`list` <:obj:`str`>
        """
        self.__profileManager.mutedMotorFilters = filters

    #: (:obj:`list` <:obj:`str`>) muted motor filters
    mutedMotorFilters = property(
        __getMutedMotorFilters,
        __setMutedMotorFilters,
        doc='muted motor filters')

    def __getMasterTimerFirst(self):
        """ get method for masterTimerFirst attribute

        :returns: master channels with the 0 index
        :rtype: :obj:`bool`
        """
        return self.__profileManager.masterTimerFirst

    def __setMasterTimerFirst(self, flag):
        """ set method for masterTimerFirst attribute

        :param components: master channels with the 0 index
        :type components: :obj:`bool`
        """
        self.__profileManager.masterTimerFirst = flag

    #: (:obj:`bool`) master channels with the 0 index
    masterTimerFirst = property(
        __getMasterTimerFirst,
        __setMasterTimerFirst,
        doc='master timer channels with the 0 index')

    def __getMasterTimer(self):
        """ get method for masterTimer attribute

        :returns: master channels with the 0 index
        :rtype: :obj:`bool`
        """
        return self.__profileManager.masterTimer

    def __setMasterTimer(self, flag):
        """ set method for masterTimer attribute

        :param components: master channels with the 0 index
        :type components: :obj:`bool`
        """
        self.__profileManager.masterTimer = flag

    #: (:obj:`bool`) set master channels
    masterTimer = property(
        __getMasterTimer,
        __setMasterTimer,
        doc='set master timer/monitor for older MGs')

    def __getConfigDevice(self):
        """ get method for configDevice attribute

        :returns: name of configDevice
        :rtype: :obj:`str`
        """
        return self.__selector["ConfigDevice"]

    def __setConfigDevice(self, name):
        """ set method for configDevice attribute

        :param name: name of configDevice
        :type name: :obj:`str`
        """
        if name != self.__selector["ConfigDevice"]:
            self.__selector["ConfigDevice"] = name
            self.switchProfile(toActive=False)

    #: (:obj:`str`) the json data string
    configDevice = property(__getConfigDevice, __setConfigDevice,
                            doc='configuration server device name')

    def __getPoolBlacklist(self):
        """ get method for poolBlacklist attribute

        :returns: name of poolBlacklist
        :rtype: :obj:`list` <:obj:`str`>
        """
        return self.__msp.poolBlacklist

    def __setPoolBlacklist(self, names):
        """ set method for poolBlacklist attribute

        :param names: names of poolBlacklist
        :type names: :obj:`list` <:obj:`str`>
        """
        self.__msp.poolBlacklist = names

    #: (:obj:`list` <:obj:`str`>) black list of pools
    poolBlacklist = property(__getPoolBlacklist, __setPoolBlacklist,
                             doc='pool black list')

    def __getTangoHostTimeout(self):
        """ get method for tangoHostTimeout attribute

        :returns: timeout of probing other tango hosts in seconds
        :rtype: :obj:`float`
        """
        return self.__msp.tangoHostTimeout

    def __setTangoHostTimeout(self, timeout):
        """ set method for tangoHostTimeout attribute

        :param timeout: timeout of probing other tango hosts in seconds,
                        0 switches it off
        :type timeout: :obj:`float`
        """
        self.__msp.tangoHostTimeout = float(timeout or 0)
        TangoHosts.SETTINGS["timeout"] = self.__msp.tangoHostTimeout

    #: (:obj:`float`) timeout of probing other tango hosts in seconds
    tangoHostTimeout = property(
        __getTangoHostTimeout, __setTangoHostTimeout,
        doc='timeout of probing other tango hosts in seconds')

    def __getStepAttributes(self):
        """ get method for stepAttributes attribute

        :returns: mode of attributes of STEP fields in h5maps of BLISS scans,
                  i.e. ``target``, ``dataset`` or ``none``
        :rtype: :obj:`str`
        """
        return self.__stepAttributes

    def __setStepAttributes(self, mode):
        """ set method for stepAttributes attribute

        :param mode: mode of attributes of STEP fields in h5maps of BLISS
                     scans, i.e. ``target``: attributes of the linked BLISS
                     datasets, ``dataset``: datasets of the profile with
                     their attributes, ``none``: no attributes,
                     ``target`` if empty
        :type mode: :obj:`str`
        """
        mode = str(mode or STEP_ATTRIBUTES[0]).strip().lower()
        if mode not in STEP_ATTRIBUTES:
            raise ValueError(
                "StepAttributes: '%s' is not one of %s"
                % (mode, ", ".join(STEP_ATTRIBUTES)))
        self.__stepAttributes = mode

    #: (:obj:`str`) mode of attributes of STEP fields in h5maps of BLISS scans
    stepAttributes = property(
        __getStepAttributes, __setStepAttributes,
        doc='mode of attributes of STEP fields in h5maps of BLISS scans')

    def __setProfileConfiguration(self, jconf):
        """ set method for configuration attribute

        :param name: name of configuration
        :type name: :obj:`str`
        """
        dct = json.loads(jconf)
        udata = dct.get("UserData", {})
        if self.globalUserData:
            jname = Utils.stringToDictJson(udata)
            self.__guserdata = jname

        self.__selector.set(dct)
        self.storeProfile()

    def __getProfileConfiguration(self):
        """ get method for configuration attribute

        :returns: configuration
        :rtype: :obj:`str`
        """
        if self.globalUserData and self.__guserdata is not None:
            if self.__selector["UserData"] != self.__guserdata:
                self.__selector["UserData"] = self.__guserdata
                self.storeProfile()
        else:
            self.__guserdata = self.__selector["UserData"]
        return json.dumps(self.__selector.get())

    #: (:obj:`str`) the json data string
    profileConfiguration = property(
        __getProfileConfiguration,
        __setProfileConfiguration,
        doc='preselected components group')

    def __setAppendEntry(self, ae):
        """ set method for appendEntry attribute

        :param ae: appendEntry flag
        :type ae: :obj:`bool`
        """
        self.__selector["AppendEntry"] = bool(ae)
        self.storeProfile()

    def __getAppendEntry(self):
        """ get method for appendEntry attribute

        :returns: flag of appendEntry
        :rtype: :obj:`bool`
        """
        return bool(self.__selector["AppendEntry"])

    #: (:obj:`bool`) the json data string
    appendEntry = property(
        __getAppendEntry,
        __setAppendEntry,
        doc='flag for append entry')

    def __getUserData(self):
        """ get method for userData attribute

        :returns: userData json dictionary
        :rtype: :obj:`str`
        """
        if self.globalUserData and self.__guserdata is not None:
            if self.__selector["UserData"] != self.__guserdata:
                self.__selector["UserData"] = self.__guserdata
                self.storeProfile()
        else:
            self.__guserdata = self.__selector["UserData"]
        return self.__guserdata

    def __setUserData(self, udata):
        """
        set method for userData attribute

        :param udata: userData json dictionary
        :type udata: :obj:`str`
        """
        jname = Utils.stringToDictJson(udata)
        if self.globalUserData:
            self.__guserdata = jname
        if self.__selector["UserData"] != jname:
            self.__selector["UserData"] = jname
            self.storeProfile()

    #: (:obj:`str`) the json data string
    userData = property(
        __getUserData,
        __setUserData,
        doc='client data record')

    def __getDeviceGroups(self):
        """ get method for deviceGroups attribute

        :returns: deviceGroups json dictionary
        :rtype: :obj:`str`
        """
        try:
            ldct = json.loads(self.__deviceGroups)
            if not isinstance(ldct, dict):
                raise Exception("DeviceGroups is not a JSON dictionary")
            for vl in ldct.values():
                if not isinstance(vl, list):
                    raise Exception(
                        "DeviceGroups is not a JSON dictionary of lists")
            return self.__deviceGroups
        except Exception:
            return self.__defaultDeviceGroups

    def __setDeviceGroups(self, groups):
        """ sets method for deviceGroups attribute

        :param groups: name of deviceGroups
        :type groups: :obj:`str`
        """
        jname = Utils.stringToDictJson(groups)
        #: device groups
        self.__deviceGroups = jname

    #: (:obj:`str`) the json data string
    deviceGroups = property(
        __getDeviceGroups,
        __setDeviceGroups,
        doc='device groups')

    def __getConfigVariables(self):
        """ get method for configVariables attribute

        :returns: name of configVariables
        :rtype: :obj:`str`
        """
        return self.__selector["ConfigVariables"]

    def __setConfigVariables(self, name):
        """ set method for configVariables attribute

        :param name: name of configVariables
        :type name: :obj:`str`
        """
        jname = Utils.stringToDictJson(name)
        if self.__selector["ConfigVariables"] != jname:
            self.__selector["ConfigVariables"] = jname
            self.storeProfile()

    #: (:obj:`str`) the json variables string
    configVariables = property(
        __getConfigVariables,
        __setConfigVariables,
        doc='configuration variables')

    def __getStepDatSources(self):
        """ get method for dataSourceGroup attribute

        :returns: names of STEP dataSources
        :rtype: :obj:`str`
        """
        inst = self.__selector.setConfigInstance()
        if inst.stepdatasources:
            return inst.stepdatasources
        else:
            return "[]"

    def __setStepDatSources(self, names):
        """ set method for dataSourceGroup attribute
        :param names: names of STEP dataSources
        :type names: :obj:`str`
        """
        inst = self.__selector.setConfigInstance()
        inst.stepdatasources = names

    #: (:obj:`str`) the json data string
    stepdatasources = property(
        __getStepDatSources,
        __setStepDatSources,
        doc='step datasource list')

    def __getLinkDatSources(self):
        """ get method for dataSourceGroup attribute

        :returns: names of link dataSources
        :rtype: :obj:`str`
        """
        inst = self.__selector.setConfigInstance()
        if inst.linkdatasources:
            return inst.linkdatasources
        else:
            return "[]"

    def __setLinkDatSources(self, names):
        """ set method for dataSourceGroup attribute
        :param names: names of link dataSources
        :type names: :obj:`str`
        """
        inst = self.__selector.setConfigInstance()
        inst.linkdatasources = names

    #: (:obj:`str`) the json data string
    linkdatasources = property(
        __getLinkDatSources,
        __setLinkDatSources,
        doc='link datasource list')

    def __getExtraLinkDatSources(self):
        """ get method for extra link dataSource attribute

        :returns: names of extra link dataSources
        :rtype: :obj:`str`
        """
        inst = self.__selector.setConfigInstance()
        if inst.extralinkdatasources:
            return inst.extralinkdatasources
        else:
            return "[]"

    def __setExtraLinkDatSources(self, names):
        """ set method for dataSourceGroup attribute
        :param names: names of extra link dataSources
        :type names: :obj:`str`
        """
        inst = self.__selector.setConfigInstance()
        inst.extralinkdatasources = names

    #: (:obj:`str`) the json data string
    extralinkdatasources = property(
        __getExtraLinkDatSources,
        __setExtraLinkDatSources,
        doc='link datasource list')

    def __getCanFailDatSources(self):
        """ get method for dataSourceGroup attribute

        :returns: names of canfail dataSources
        :rtype: :obj:`str`
        """
        inst = self.__selector.setConfigInstance()
        if inst.canfaildatasources:
            return inst.canfaildatasources
        else:
            return "[]"

    def __setCanFailDatSources(self, names):
        """ set method for dataSourceGroup attribute
        :param names: names of canfail dataSources
        :type names: :obj:`str`
        """
        inst = self.__selector.setConfigInstance()
        inst.canfaildatasources = json.dumps(list(
            set(self.defaultCanFailDataSources) |
            set(json.loads(names))))

    #: (:obj:`str`) the json data string
    canfaildatasources = property(
        __getCanFailDatSources,
        __setCanFailDatSources,
        doc='canfail datasource list')

    def channelProperties(self, ptype):
        """ provides channel properties of the given type

        :param ptype: property type
        :type ptype: :obj:`str`
        :returns:  json dictionary with channel properties
        :rtype: :obj:`str`
        """
        props = json.loads(self.__selector["ChannelProperties"])
        if ptype in props.keys():
            return json.dumps(props[ptype])
        else:
            return '{}'

    def setChannelProperties(self, typeandvariables):
        """ sets channel properties of the given type

        :param typeandvariables:
               (property type, json dictionary of channel propertie values)
        :type typeandvariables: (:obj:`str`, :obj:`str`)
        """
        ptype, variables = typeandvariables
        jvar = Utils.stringToDictJson(variables)
        props = json.loads(self.__selector["ChannelProperties"])
        if ptype in props.keys():
            lvar = json.dumps(props[ptype])
        else:
            lvar = '{}'
        if lvar != jvar:
            props[ptype] = json.loads(jvar)
            self.__selector["ChannelProperties"] = json.dumps(props)
            self.storeProfile()

    def __getMntGrp(self):
        """ get method for mntGrp attribute

        :returns: name of mntGrp
        :rtype: :obj:`str`
        """
        return self.__selector["MntGrp"]

    def __setMntGrp(self, name):
        """ set method for mntGrp attribute

        :param name: name of mntGrp
        :type name: :obj:`str`
        """
        self.__selector["MntGrp"] = name

    #: (:obj:`str`) the json data string
    mntGrp = property(__getMntGrp, __setMntGrp,
                      doc='measurement group')

    def __getDoor(self):
        """ get method for door attribute

        :rtype: :obj:`str`
        :returns: name of door
        """
        return self.__selector["Door"]

    def __setDoor(self, name):
        """ set method for door attribute

        :type name: :obj:`str`
        :param name: name of door
        """
        self.__selector["Door"] = name
        self.__msp.updateMacroServer(self.__selector["Door"])

    #: (:obj:`str`) the json data string
    door = property(__getDoor, __setDoor,
                    doc='door server device name')

    def __getMacroServer(self):
        """ get method for macro server attribute

        :returns: name of macro server
        :rtype :obj:`str`
        """
        return self.__msp.getMacroServer(self.__selector["Door"])

    #: (:obj:`str`) the json data string
    macroServer = property(__getMacroServer,
                           doc='macroserver device name')

    def __getBackend(self):
        """ get method for backend attribute

        :returns: scan backend name, i.e. ``sardana``, ``bliss`` or ``null``
        :rtype: :obj:`str`
        """
        return self.__msp.name

    #: (:obj:`str`) scan backend name
    backend = property(__getBackend,
                       doc='scan backend name')

    def __getWriterDevice(self):
        """ get method for writerDevice attribute

        :returns: name of writerDevice
        :rtype: :obj:`str`
        """
        return self.__selector["WriterDevice"]

    def __setWriterDevice(self, name):
        """ set method for writerDevice attribute

        :param name: name of writerDevice
        :type name: :obj:`str`
        """
        self.__selector["WriterDevice"] = name
        self.storeProfile()

    #: (:obj:`str`) the json data string
    writerDevice = property(__getWriterDevice, __setWriterDevice,
                            doc='Writer device name')

    def __getScanDir(self):
        """ get method for ScanDir attribute

        :returns: name of ScanDir
        :rtype: :obj:`str`
        """
        ms = self.__selector.getMacroServer()
        return Utils.tostr(self.__msp.getEnv('ScanDir', ms))

    def __setScanDir(self, name):
        """ set method for ScanDir attribute

        :param name: name of ScanDir
        :type name: :obj:`str`
        """
        ms = self.__selector.getMacroServer()
        self.__msp.setEnv('ScanDir', Utils.tostr(name), ms)

    #: the json data string
    scanDir = property(__getScanDir, __setScanDir,
                       doc='scan directory')

    def __getScanID(self):
        """ get method for ScanID attribute

        :returns: name of ScanID
        :rtype: :obj:`int`
        """
        ms = self.__selector.getMacroServer()
        sid = self.__msp.getEnv('ScanID', ms)
        try:
            return int(sid)
        except Exception:
            self._streams.error(
                "Settings::Settings() - "
                "ScanID wrongly defined (%s)" % sid)
            return -1
            # print(str(e))

    def __setScanID(self, name):
        """ set method for ScanID attribute

        :param name: name of ScanID
        :type name: :obj:`int`
        """
        ms = self.__selector.getMacroServer()
        self.__msp.setEnv('ScanID', name, ms)

    #: (:obj:`int`) the json data string
    scanID = property(__getScanID, __setScanID,
                      doc='scan id')

    def __getScanFile(self):
        """ get method for ScanFile attribute

        :returns: name of ScanFile
        :rtype: :obj:`str`
        """
        ms = self.__selector.getMacroServer()
        val = self.__msp.getEnv('ScanFile', ms)
        ret = [val] if isinstance(val, (str, str)) else val
        return json.dumps(ret)

    def __setScanFile(self, name):
        """ set method for ScanFile attribute

        :param name: name of ScanFile
        :type name: :obj:`str`
        """
        jname = json.loads(Utils.stringToListJson(name))

        ms = self.__selector.getMacroServer()
        if isinstance(jname, (list, tuple)) and len(jname) == 1:
            jname = jname[0]
        self.__msp.setEnv('ScanFile', jname, ms)

    #: (:obj:`str`) the json data string
    scanFile = property(__getScanFile, __setScanFile,
                        doc='scan file(s)')

    def variableComponents(self):
        """ provides components for all variables

        :returns: json dictionary with components for all variables
        :rtype: :obj:`str`
        """
        acps = self.availableComponents()
        vrs = {}
        for cp in acps:
            vr = self.__configCommand("componentVariables", cp) or []
            if vr:
                for v in vr:
                    if v not in vrs:
                        vrs[v] = []
                    vrs[v].append(cp)

        jdc = json.dumps(vrs)
        return jdc

    def componentDescription(self):
        """ provides description of all components

        :returns: JSON string with description of all components
        :rtype: :obj:`str`
        """
        dc = self.__profileManager.cpdescription(full=True)
        jdc = json.dumps(dc)
        return jdc

    def fullDeviceNames(self):
        """ provides full names of pool devices

        :returns: JSON string with full names of pool devices
        :rtype: :obj:`str`
        """
        pools = self.__selector.getPools()
        return json.dumps(PoolUtils.getFullDeviceNames(pools))

    def availableTimers(self):
        """ provides available Timers from MacroServer pools

        :returns:  available Timers from MacroServer pools
        :rtype: :obj:`list` <:obj:`str`>
        """
        pools = self.__selector.getPools()
        return PoolUtils.getTimers(pools, self.timerFilters)

    def mutedChannels(self):
        """ provides muted channels from pool

        :returns: muted channels from pool
        :rtype: :obj:`list` <:obj:`str`>
        """
        pools = self.__selector.getPools()
        nexusconfig_device = self.__selector.setConfigInstance()
        res = set(PoolUtils.filterNames(pools, self.mutedChannelFilters))
        avds = TangoUtils.command(nexusconfig_device,
                                  "availableDataSources")
        try:
            xmls = TangoUtils.command(
                nexusconfig_device, "dataSources")
            dsxmls = dict(zip(avds, xmls))
        except Exception:
            dsxmls = {}
            for ds in avds:
                try:
                    dsxmls[Utils.tostr(ds)] = TangoUtils.command(
                        nexusconfig_device, "dataSources",
                        [Utils.tostr(ds)])[0]
                except Exception:
                    pass
        lst = []
        for ds, dsxml in dsxmls.items():
            root = et.fromstring(bytes(dsxml, "UTF-8"),
                                 parser=XMLParser(collect_ids=False))
            nodes = root.findall(".//datasource")
            if nodes:
                record = Utils.getRecord(nodes[0])
                lst.append(json.dumps({"name": ds, "full_name": record}))
        res.update(set(PoolUtils.filterNames(
            None, self.mutedChannelFilters, lst)))
        return list(res)

#  commands

    def __configCommand(self, command, *var):
        """ executes command on configuration server

        :param command: command name
        :type command: :obj:`str`
        :param var: command parameter list
        :type var: [ `any` ]
        :returns: command result
        :rtype: `any`
        """
        return self.__selector.configCommand(command, *var)

    def mandatoryComponents(self):
        """ mandatory components

        :returns: list of mandatory components
        :rtype: :obj:`list` <:obj:`str`>
        """
        mc = self.__configCommand("mandatoryComponents") or []
        return mc

    def availableComponents(self):
        """ available components

        :returns: list of available components
        :rtype: :obj:`list` <:obj:`str`>
        """
        ac = self.__configCommand("availableComponents") or []
        return ac

    def availableProfiles(self):
        """ available selections

        :returns: list of available selections
        :rtype: :obj:`list` <:obj:`str`>
        """
        ac = self.__configCommand("availableSelections") or []
        return ac

    def availableDataSources(self):
        """ available datasources

        :returns: list of available datasources
        :rtype: :obj:`list` <:obj:`str`>
        """
        ad = self.__configCommand("availableDataSources") or []
        return ad

    def poolElementNames(self, listattr):
        """ provides names from given pool listattr

        :param listattr: name of pool attribute with a element list
        :type listattr: :obj:`str`
        :returns: names from given pool listattr
        :rtype: :obj:`list` <:obj:`str`>
        """
        return self.__selector.poolElementNames(listattr)

    def saveProfile(self):
        """ saves configuration
        """
        with open(self.profileFile, "w+") as fl:
            json.dump(self.__selector.get(), fl)

    def storeProfile(self):
        """ saves configuration
        """
        self.__selector.storeSelection()

    def fetchProfile(self):
        """ fetch configuration
        """
        self.__profileManager.fetchProfile()

    def syncProfile(self):
        """ fetch configuration
        """
        self.__profileManager.fetchProfile(sync=True)

    def clearCache(self):
        """ clear Cache

        removes also the cache components stored in the configuration
        server, i.e. ``__configuration_<mntgrp>__``
        """
        self.__cached = {}
        #: ((:obj:`str`, :obj:`str`)) cache component and its key
        #:    validated by cacheComponent, used once by componentSources
        self.__validated = None
        #: (:obj:`dict` <:obj:`str`, (:obj:`tuple`, :obj:`str`)>)
        #:    datasource descriptions of cache components by their keys
        self.__cachedSources = {}
        try:
            for cp in self.availableComponents():
                if cp.startswith("__configuration_") and cp.endswith("__"):
                    self.__configCommand("deleteComponent", cp)
        except Exception as e:
            self._streams.debug(
                "clearCache: cache components cannot be removed: %s"
                % str(e))

    def loadProfile(self):
        """ loads configuration
        """
        with open(self.profileFile, "r") as fl:
            self.__selector.set(json.load(fl))

    def componentClientSources(self, cps):
        """ provides description of client datasources

        :param cps: component names
        :type cps: :obj:`list` <:obj:`str`>
        :returns: JSON string with description of client datasources
        :rtype: :obj:`str`
        """
        nexusconfig_device = self.__selector.setConfigInstance()
        describer = Describer(nexusconfig_device)
        if cps:
            cp = cps
        else:
            cp = self.components
        dc = describer.components(cp, '', 'CLIENT', self.configVariables)
        jdc = json.dumps(dc)
        return jdc

    def componentSources(self, cps):
        """ provides description of datasources

        :param cps: component names
        :type cps: :obj:`list` <:obj:`str`>
        :returns: JSON string with description of client datasources
        :rtype: :obj:`str`
        """
        # the descriptions of a cache component validated just before,
        # e.g. at the scan start, depend only on its key and the variables
        validated, self.__validated = self.__validated, None
        memokey = None
        if validated and cps and list(cps) == [validated[0]]:
            try:
                # e.g. changed components or selection since the validation
                current = self.__currentCacheKey()
            except Exception:
                current = None
            if current == validated[1]:
                memokey = (validated[1], Utils.tostr(self.configVariables))
            if memokey is not None:
                memo = self.__cachedSources.get(validated[0])
                if memo is not None and memo[0] == memokey:
                    return memo[1]
        nexusconfig_device = self.__selector.setConfigInstance()
        describer = Describer(nexusconfig_device)
        if cps:
            cp = cps
        else:
            cp = self.components
        dc = describer.components(cp, '', '', self.configVariables)
        jdc = json.dumps(dc)
        if memokey is not None:
            self.__cachedSources[validated[0]] = (memokey, jdc)
        return jdc

    def createWriterConfiguration(self, cps):
        """ create configuration and clean stepdatasources and linkdatasources

        :param cps: component names
        :type cps: :obj:`list` <:obj:`str`>
        :returns: JSON string with description of client datasources
        :rtype: :obj:`str`
        """
        nexusconfig_device = self.__selector.setConfigInstance()
        if self.__profileManager.writeallmotorpositions:
            poolmotors = self.__profileManager.getPoolMotors()
            nexusconfig_device.extralinkdatasources = json.dumps(
                self.__profileManager.poolMotorDataSources(
                    poolmotors, nexusconfig_device))
        else:
            nexusconfig_device.extralinkdatasources = "[]"

        empty = True
        if cps:
            cp = cps
            empty = False
        else:
            cp = self.components
        try:
            TangoUtils.command(
                nexusconfig_device, "createConfiguration", cp)
        except tango.CommunicationFailed as cf:
            if len(cf.args) >= 2 and \
               cf.args[1].reason == "API_DeviceTimedOut":
                TangoUtils.wait(nexusconfig_device)
            else:
                raise
        nexusconfig_device.stepdatasources = "[]"
        nexusconfig_device.linkdatasources = "[]"
        nexusconfig_device.extralinkdatasources = "[]"
        xml = Utils.tostr(nexusconfig_device.xmlstring)
        if self.cacheConfiguration:
            mg = self.__getMntGrp()
            if mg:
                mxml = Utils.tostr(nexusconfig_device.xmlcache)
                if mxml:
                    cpnm = self.__cachecpname(mg)
                    self.__storeCache(nexusconfig_device, mxml, cpnm)
                    if empty or cpnm not in self.__cached.keys():
                        self.__cached[cpnm] = None
                    nexusconfig_device.xmlstring = xml
        return xml

    def cacheWriterConfiguration(self, cps):
        """ create cache and clean stepdatasources and linkdatasources

        :param cps: component names
        :type cps: :obj:`list` <:obj:`str`>
        :returns: JSON string with description of client datasources
        :rtype: :obj:`str`
        """
        nexusconfig_device = self.__selector.setConfigInstance()
        if self.__profileManager.writeallmotorpositions:
            poolmotors = self.__profileManager.getPoolMotors()
            nexusconfig_device.extralinkdatasources = json.dumps(
                self.__profileManager.poolMotorDataSources(
                    poolmotors, nexusconfig_device))
        else:
            nexusconfig_device.extralinkdatasources = "[]"
        if cps:
            cp = cps
        else:
            cp = self.components
        try:
            TangoUtils.command(
                nexusconfig_device, "createCache", cp)
        except tango.CommunicationFailed as cf:
            if len(cf.args) >= 2 and \
               cf.args[1].reason == "API_DeviceTimedOut":
                TangoUtils.wait(nexusconfig_device)
            else:
                raise
        nexusconfig_device.stepdatasources = "[]"
        nexusconfig_device.linkdatasources = "[]"
        nexusconfig_device.extralinkdatasources = "[]"
        xml = Utils.tostr(nexusconfig_device.xmlstring)
        if self.cacheConfiguration:
            mg = self.__getMntGrp()
            if mg:
                mxml = Utils.tostr(nexusconfig_device.xmlcache)
                if mxml:
                    cpnm = self.__cachecpname(mg)
                    self.__storeCache(nexusconfig_device, mxml, cpnm)
                    self.__cached[cpnm] = None
                    nexusconfig_device.xmlstring = xml
        return xml

    def updateConfigVariables(self):
        """  sends ConfigVariables into ConfigServer
        and updates serialno if appendEntry selected
        """
        confvars = self.configVariables
        nexusconfig_device = self.__selector.setConfigInstance()
        jvars = json.loads(confvars)
        cvars = json.loads(nexusconfig_device.variables)
        # appending scans to one file?
        if self.appendEntry and 'serialno' not in jvars.keys():
            # an entry name should contain $var.serialno
            if 'serialno' in cvars.keys():
                try:
                    sn = int(cvars["serialno"])
                    sn += 1
                    cvars["serialno"] = Utils.tostr(sn)
                except ValueError:
                    pass
            else:
                cvars["serialno"] = Utils.tostr(1)
            jvars["serialno"] = cvars["serialno"]
            confvars = json.dumps(jvars)
        nexusconfig_device.variables = Utils.tostr(confvars)
        props = json.loads(self.channelProperties("canfail"))
        sprops = set([ky for ky, vl in props.items() if vl])
        nexusconfig_device.canfaildatasources = json.dumps(
            list(sprops | set(self.defaultCanFailDataSources)))

    def preselectComponents(self):
        """ checks existing controllers of pools
        """
        if self.__profileManager.checkdescription:
            # print("PC1", self.__selector["ComponentPreselection"])
            self.__selector.preselect()
            # print("PC2", self.__selector["ComponentPreselection"])
        gc.collect()

    def resetPreselectedComponents(self):
        """ reset preselected Components to defaultPreselectedComponents
        """
        # print(self.defaultPreselectedComponents)
        # print("RPC1", self.__selector["ComponentPreselection"])
        self.__selector.resetPreselectedComponents(
            list(self.defaultPreselectedComponents))
        # print("RPC2", self.__selector["ComponentPreselection"])
        # print(self.defaultPreselectedComponents)
        self.__selector["DataSourcePreselection"] = '{}'
        # print("RPC3", self.__selector["ComponentPreselection"])
        self.preselectComponents()
        # print("RPC4", self.__selector["ComponentPreselection"])
        self.storeProfile()
        # print("RPC5", self.__selector["ComponentPreselection"])

    def deleteAllProfiles(self):
        """ clear all selections
        """
        avsel = self.availableProfiles()
        if avsel:
            inst = self.__selector.setConfigInstance()
            for name in avsel:
                inst.deleteSelection(name)

    def dataSourceDescription(self, datasources):
        """ describe datasources

        :param datasources: list for datasource names
        :type datasources: :obj:`list` <:obj:`str`>
        :returns: list of dictionary with description of datasources
        :rtype: [{"dsname": :obj:`str`, "dstype": :obj:`str`, \
                  "record": :obj:`str`}, ...]
        """
        nexusconfig_device = self.__selector.setConfigInstance()
        describer = Describer(nexusconfig_device)
        return describer.dataSources(datasources)

    def createDataSources(self, datasources):
        """ creates datasources of tango sources

        :param datasources:  JSON dictionary with
                             {``dsname``: ``tangosource``, ...}
                             or ``dsname tangosource ...`` pairs separated
                             by spaces, commas or semicolons
        :type datasources: :obj:`str`
        """
        if not datasources or datasources == "Not initialised":
            jdss = {}
        else:
            try:
                jdss = json.loads(datasources)
                if not isinstance(jdss, dict):
                    raise ValueError("not a dictionary")
            except ValueError:
                # ':' belongs to tango sources, i.e. host:port
                lst = re.sub("[,;]", " ", datasources).split()
                if len(lst) % 2:
                    raise ValueError(
                        "CreateDataSources: odd number of items in '%s'"
                        % datasources)
                jdss = dict(zip(lst[::2], lst[1::2]))
        tangods = [[name, name, source] for name, source in jdss.items()]
        # an existing datasource with the same record is used, but not one
        # with the source only as its client
        jds = self.__profileManager.createDataSources(
            tangods, clients=False)
        for name, source in jdss.items():
            if jds.get(source) and jds[source] != name:
                self._streams.warn(
                    "CreateDataSources: %s is not created, the datasource "
                    "%s has the source %s" % (name, jds[source], source))
        failed = sorted("%s: %s" % (name, source)
                        for name, source in jdss.items()
                        if not jds.get(source))
        if failed:
            raise ValueError(
                "CreateDataSources: cannot create datasources of %s, "
                "sources should be tango attributes, e.g. "
                "host:port/domain/family/member/attribute, "
                "domain/family/member/attribute or alias/attribute"
                % ", ".join(failed))

    def addStepDataSources(self, datasources):
        """ describe datasources

        :param datasources: list for datasource names
        :type datasources: :obj:`list` <:obj:`str`>
        :returns: list of datasources not found in components
        :rtype: :obj:`list` <:obj:`str`>
        """
        inst = self.__selector.setConfigInstance()
        describer = Describer(inst)
        cp = self.components
        cpdss = describer.components(cp, '', '', self.configVariables)
        dss = [ds["dsname"]
               for ds in cpdss if ds["strategy"] in ['INIT', 'FINAL']]

        dsources = set(datasources or [])
        found = json.dumps(list(dsources & set(dss)))
        notfound = list(dsources - set(dss))
        inst.stepdatasources = found
        inst.linkdatasources = found
        return notfound

# MntGrp methods

    def deleteProfile(self, name):
        """ deletes mntgrp

        :param name: mntgrp name
        :type name: :obj:`str`
        """
        self.__profileManager.deleteProfile(name)

    def mntGrpConfiguration(self):
        """ provides configuration of mntgrp

        :returns: string with mntgrp configuration
        :rtype: :obj:`str`
        """
        return self.__profileManager.mntGrpConfiguration()

    def isMntGrpUpdated(self):
        """ check if active measurement group was changed

        :returns: True if it is different to the current setting
        :rtype: :obj:`bool`
        """
        return self.__profileManager.isMntGrpUpdated()

    def updateMntGrp(self):
        """ set active measurement group from components

        :returns: string with mntgrp configuration
        :rtype: :obj:`str`
        """
        reset = False
        if self.resetInvalidDoor:
            reset = not self.__selector.isDoorValid()
        return self.__profileManager.updateProfile(False, reset)

    def switchProfile(self, toActive=True):
        """ switch to active measurement

        :param toActive: if False update the current profile
        :type toActive: :obj:`bool`
        """
        self.__profileManager.switchProfile(toActive)

    def updateProfile(self):
        """ update profile and measurement group

        :returns: string with mntgrp configuration
        :rtype: :obj:`str`
        """
        if not self.__msp.isDoorRunning(self.__selector.getMacroServer()):
            return self.__profileManager.updateProfile(True)
        else:
            raise Exception(
                "Door is RUNNING. Cannot update the Measurement Group")

    def importMntGrp(self):
        """ import setting from active measurement
        """
        self.__profileManager.importMntGrp()

    def availableMntGrps(self):
        """ available mntgrps

        :returns: list of available measurement groups
        :rtype: :obj:`list` <:obj:`str`>
        """
        if not self.mergeProfilesToMntGrps:
            return self.__profileManager.availableMntGrps()
        else:
            avmgs = self.__profileManager.availableMntGrps() or []
            avprs = self.availableProfiles() or []
            for pr in avprs:
                if pr not in avmgs:
                    avmgs.append(pr)
            return avmgs

# Dynamic component methods

    def createDynamicComponent(self, params):
        """ creates dynamic component

        :param params: datasource parameters
        :type params: :obj:`list` <:obj:`str`>
        :returns: dynamic component name
        :rtype: :obj:`str`
        """
        nexusconfig_device = self.__selector.setConfigInstance()
        dcpcreator = DynamicComponent(
            nexusconfig_device, self.defaultNeXusPath, self.defaultNeXusType,
            self.defaultUserDataPath, backend=self.__msp)
        if isinstance(params, (list, tuple)):
            if len(params) > 0 and params[0]:
                dcpcreator.setStepDSources(
                    json.loads(params[0]))
            else:
                dcpcreator.setStepDSources(self.selectedDataSources())
            if len(params) > 1 and params[1]:
                dcpcreator.setStepDictDSources(json.loads(params[1]))
            if len(params) > 2 and params[2]:
                dcpcreator.setInitDSources(json.loads(params[2]))
            else:
                dcpcreator.setInitDSources(self.preselectedDataSources())

        # pools = self.__selector.getPools()
        # channelsources = PoolUtils.getChannelSources(self.__pools, aliases)

        withoutLinks = self.components
        links = json.loads(self.channelProperties("link"))
        for ds in withoutLinks:
            links[ds] = False

        dcpcreator.setLabelParams(
            self.channelProperties("label"),
            self.channelProperties("nexus_path"),
            json.dumps(links),
            self.channelProperties("data_type"),
            self.channelProperties("shape"),
            self.channelProperties("data_units"))
        dcpcreator.setDefaultLinkPath(
            bool(self.__selector["DefaultDynamicLinks"]),
            Utils.tostr(self.__selector["DefaultDynamicPath"]))

        return dcpcreator.create()

    def removeDynamicComponent(self, name):
        """ removes dynamic component

        :param name: dynamic component name
        :type name: :obj:`str`
        """
        nexusconfig_device = self.__selector.setConfigInstance()
        dcpcreator = DynamicComponent(nexusconfig_device)
        dcpcreator.remove(name)

# Environment methods:

    def scanEnvVariables(self):
        """ gets Scan Environment Data

        :returns: JSON String with important variables
        :rtype: :obj:`str`
        """
        return self.__selector.getScanEnvVariables()

    def setScanEnvVariables(self, jdata):
        """ sets Scan Environment Data

        :param jdata: JSON String with important variables
        :type jdata: :obj:`str`
        """
        return self.__selector.setScanEnvVariables(jdata)

    def importEnvProfile(self):
        """ imports all Enviroutment Data
        """
        self.__selector.importEnv()

    def exportEnvProfile(self):
        """ exports all Enviroutment Data
        """
        nenv = {}
        commands = {
            "components": "Components",
            "dataSources": "DataSources"
        }
        for attr, name in commands.items():
            vl = getattr(self, attr)
            nenv[Utils.tostr(name)] = vl
        self.__selector.exportEnv(cmddata=nenv)
