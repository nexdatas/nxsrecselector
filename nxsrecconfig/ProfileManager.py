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

"""  ProfileManager """

import json
import logging
import time

from .Utils import TangoUtils, PoolUtils, Utils, DEFAULT_UNITS
from .Describer import Describer

try:
    from nxstools.nxsxml import (XMLFile, NDSource)
    #: (:obj:`bool`) flag for nxstools installed
    NXSTOOLS = True
except ImportError:
    NXSTOOLS = False


#: (:obj:`list` <:obj:`str`>) default data names
#: (:obj:`list` <:obj:`int`>) plot types of channel properties,
#:    i.e. Spectrum (1) and Image (2), No (0) is set by UnplottedComponents
PLOT_TYPES = [1, 2]

DEFAULT_RECORD_KEYS = ['serialno', 'end_time', 'start_time',
                       'point_nb', 'timestamps', 'scan_title',
                       'filename', 'end_reason']

#: (:obj:`list` <:obj:`str`>) pool attributes with element lists
POOL_ELEMENT_LISTS = ["AcqChannelList", "ExpChannelList", "MotorList",
                      "IORegisterList", "TriggerGateList"]

#: (:obj:`str`) channel property with pool elements of the profile,
#:    see :meth:`ProfileManager.syncPoolDataSources`
POOL_ELEMENTS_KEY = "__poolelements__"

#: (:obj:`list` <:obj:`str`>) profile variables with lists of datasources
DATASOURCE_LISTS = ["OrderedChannels", "UnplottedComponents", "Timer",
                    "PreselectingDataSources"]

#: (:obj:`list` <:obj:`str`>) profile variables with dictionaries of
#:    datasources
DATASOURCE_DICTS = ["DataSourceSelection", "DataSourcePreselection"]

#: (:class:`logging.Logger`) logger
logger = logging.getLogger("nxsrecconfig")


class ProfileManager(object):

    """  Manages Measurement Group and Profile from Selector"""

    def __init__(self, selector, syncsnapshot=False,
                 writepoolmotorpositions=False,
                 writeallmotorpositions=False, syncmntgrp=False,
                 checkdescription=True):
        """ constructor

        :param selector: selector object
        :type selector: :class:`nxsrecconfig.Selector.Selector`
        :param syncsnapshot: preselection merges current ScanSnapshot
        :type syncsnapshot: :obj:`bool`
        :param writepoolmotorpositions: add dynamic components
                                        for pool motor positions
                                        without any component
        :type writepoolmotorpositions: :obj:`bool`
        :param writeallmotorpositions: add dynamic components
                                        for all pool motor positions
        :type writeallmotorpositions: :obj:`bool`
        :param syncmntgrp: selection merges current Measurement Group
        :type syncmntgrp: :obj:`bool`
        :param checkdescription: apply checks for preselected components
        :type checkdescription: :obj:`bool`
        """
        #: (:class:`nxsrecconfig.Selector.Selector`) configuration selector
        self.__selector = selector

        #: (:obj:`str`) macro server name
        self.__macroServerName = None
        #: (:class:`tango.DeviceProxy` \
        #: or :class:`nxsconfigserver.XMLConfigurator.XMLConfigurator`) \
        #:     configuration server proxy
        self.__configServer = None
        #: (:obj:`list` <:obj:`tango.DeviceProxy`>) pool server proxies
        self.__pools = None

        #: (:obj:`list` <:obj:`str`>) default preselectedComponents
        self.defaultPreselectedComponents = []

        #: (:obj:`list` <:obj:`str`>) client record keys
        self.clientRecordKeys = []

        #: (:obj:`list` <:obj:`str`>) timer filters
        self.timerFilters = ["*dgg*", "*/timer/*", "*/ctctrl0*"]

        #:  (:obj:`list` <:obj:`str`>) muted PreScan attribute filters
        self.mutedPreScanAttrFilters = []

        #:  (:obj:`list` <:obj:`str`>) muted motor filters
        self.mutedMotorFilters = []

        #: (:obj:`bool` ) master timer/monitor with the first index
        self.masterTimerFirst = True
        #: (:obj:`bool` ) set master timer/monitor like for older MGs
        self.masterTimer = False
        #: (:obj:`bool`) mntgrp with synchronization
        self.__withsynch = True

        #: (:obj:`bool`) preselection merges current ScanSnapshot
        self.__syncsnapshot = syncsnapshot

        #: (:obj:`bool`) selection merges current Measurement Group
        self.__syncmntgrp = syncmntgrp

        #: (:obj:`bool`) add dynamic components for all pool motor positions
        self.__writepoolmotorpositions = writepoolmotorpositions

        #: (:obj:`bool`) add dynamic components for all pool motor positions
        self.writeallmotorpositions = writeallmotorpositions

        #: (:obj:`list` <:obj:`str`>) datasources created by the last
        #:    createDataSources call
        self.__createdDataSources = []

        #: (:obj:`tuple`) cache key, i.e. the configuration server with its
        #:    revision, the snapshot and the pool motors, and the datasources
        #:    of the pool motors with the time of the next lookup or None
        self.__poolMotorCache = None

        #: (:obj:`dict` <:obj:`str`, :obj:`dict`>) descriptions of the
        #:    datasources of the last createDataSources or knownDataSources
        #:    call
        self.__lastDescriptions = {}

        #: (:obj:`bool`) apply checks for preselected components
        self.checkdescription = checkdescription

        #: (:obj:`bool`) remove datasources of the profile which are
        #:    removed from pools
        self.syncPoolDataSources = False

    @property
    def __backend(self):
        """ scan backend of the selector

        :returns: scan backend
        :rtype: :class:`nxsrecconfig.ScanBackend.ScanBackend`
        """
        return self.__selector.backend

    def __updateMacroServer(self):
        """ updatas MacroServer name
        """
        self.__macroServerName = self.__selector.getMacroServer()
        self.__withsynch = self.__hassynch()

    def __updateConfigServer(self):
        """ update configuration server device proxy
        """
        self.__configServer = self.__selector.setConfigInstance()

    def __updatePools(self):
        """ update device pool proxy list
        """
        self.__pools = self.__selector.getPools()
        self.__withsynch = self.__hassynch()

    def __hassynch(self):
        """ check if pool devices has TriggerGateList

        :returns: if pool devices has TriggerGateList
        :rtype: :obj:`bool`
        """
        if self.__pools:
            return hasattr(self.__pools[0], "TriggerGateList")
        return True

    def availableMntGrps(self):
        """ available mntgrps

        :returns: list of available measurement groups
        :rtype: :obj:`list` <:obj:`str`>
        """
        self.__updateMacroServer()
        self.__updatePools()
        mntgrps = None
        amntgrp = self.__backend.getEnv('ActiveMntGrp', self.__macroServerName)
        fpool = self.__getActivePool(amntgrp)
        if fpool:
            mntgrps = PoolUtils.getElementNames(
                [fpool], 'MeasurementGroupList')
        mntgrps = mntgrps if mntgrps else []

        try:
            if mntgrps:
                ind = mntgrps.index(amntgrp)
                mntgrps[0], mntgrps[ind] = mntgrps[ind], mntgrps[0]
        except ValueError:
            pass
        return mntgrps

    def poolMotorDataSources(self, motors, configserver=None):
        """ provides the datasource names of pool motors, e.g. existing
        datasources with the motors as their clients; the motor names if
        the datasources cannot be read

        :param motors: pool motors ``[(name, name, source)]``
        :type motors: :obj:`list` < [:obj:`str`, :obj:`str`, :obj:`str`] >
        :param configserver: configuration server, opened for None
        :type configserver: :class:`tango.DeviceProxy` \
             or :class:`nxsconfigserver.XMLConfigurator.XMLConfigurator`
        :returns: datasource names
        :rtype: :obj:`list` <:obj:`str`>
        """
        if not motors:
            return []
        try:
            if configserver is not None:
                self.__configServer = configserver
            else:
                self.__updateConfigServer()
            jds = self.__knownPoolMotors(motors)
        except Exception as e:
            # no reason to stop the creation of the configuration
            logger.warning(
                "ProfileManager::poolMotorDataSources() - the datasources "
                "of the pool motors cannot be found: %s" % str(e))
            jds = {}
        return [jds.get((mt[0], mt[2])) or mt[0] for mt in motors]

    def __sourceName(self, ds, jds):
        """ provides the datasource name of a source: the datasource with
        the name of the channel if it has this source, e.g. not its copy or
        another datasource with the same record, otherwise the found one

        :param ds: tango datasource with the name, label and source
        :type ds: [:obj:`str`, :obj:`str`, :obj:`str`]
        :param jds: datasources of the sources
        :type jds: :obj:`dict` <:obj:`str`, :obj:`str`>
        :returns: datasource name
        :rtype: :obj:`str`
        """
        js = self.__lastDescriptions.get(ds[0]) or {}
        if js.get("dstype") == "TANGO" and any(
                Utils.sourceMatch(ds[2], source) for source in
                [js.get("record")] + (js.get("clients") or [])):
            return ds[0]
        return jds.get(ds[2]) or ds[0]

    def __knownPoolMotors(self, motors):
        """ provides the existing datasources of pool motors, cached until
        the configuration server, its revision, the snapshot or the pool
        motors change

        :param motors: pool motors ``[(name, name, source)]``
        :type motors: :obj:`list` < [:obj:`str`, :obj:`str`, :obj:`str`] >
        :returns: datasource names of the motor names and sources
        :rtype: :obj:`dict` < (:obj:`str`, :obj:`str`), :obj:`str`>
        """
        try:
            tangods, _ = self.__preselectionSources(motors)
        except Exception as e:
            # e.g. the macro server is not available
            logger.warning(
                "ProfileManager::poolMotorDataSources() - %s" % str(e))
            tangods = []
        known = set(mt[2] for mt in tangods)
        tangods.extend(mt for mt in motors if mt[2] not in known)

        revision = self.__configRevision()
        key = (Utils.tostr(self.__selector["ConfigDevice"]), revision,
               json.dumps([list(ds) for ds in tangods]))
        cache = self.__poolMotorCache
        if revision is None or not cache or cache[0] != key or \
                (cache[2] is not None and time.time() >= cache[2]):
            jds = self.knownDataSources(tangods)
            # found again after failed lookups or descriptions
            failed = Utils.lookupsFailed() or any(
                not js.get("dstype")
                for js in self.__lastDescriptions.values())
            cache = (key, dict(((mt[0], mt[2]), self.__sourceName(mt, jds))
                               for mt in motors),
                     time.time() + Utils.DBHOSTS_RETRY_TIME
                     if failed else None)
            self.__poolMotorCache = cache
        return cache[1]

    def __configRevision(self):
        """ provides the revision of the configuration server, which
        changes with each stored or deleted datasource

        :returns: revision or None if it is not known
        :rtype: :obj:`str`
        """
        try:
            version = Utils.tostr(self.__configServer.version).split(".")
        except Exception:
            return None
        # e.g. 2.28.0.XCS.1234
        return version[-1] \
            if len(version) > 4 and version[-1].isdigit() else None

    def __preselectionSources(self, motors=None):
        """ provides the sources of the preselection: the snapshot and the
        pool motors

        :param motors: pool motors, of the pool for None
        :type motors: :obj:`list` < [:obj:`str`, :obj:`str`, :obj:`str`] >
        :returns: tango datasources ``[(name, name, source)]`` and the
                  pool motors
        :rtype: (:obj:`list` <:obj:`list`>, :obj:`list` <:obj:`list`>)
        """
        if not self.__macroServerName:
            self.__updateMacroServer()
        tangods = []
        if self.__syncsnapshot:
            snapshot = self.__backend.getEnv(
                'PreScanSnapshot', self.__macroServerName)
            tangods = [[ds[1], ds[1], ds[0]] for ds in snapshot]
        poolmotors = []
        if self.__writepoolmotorpositions or self.writeallmotorpositions:
            poolmotors = list(motors) if motors is not None \
                else (self.getPoolMotors() or [])
            tangods.extend(poolmotors)
        return tangods, poolmotors

    def getPoolMotors(self):
        """ available mntgrps

        :returns: list of available measurement groups
        :rtype: :obj:`list` <:obj:`str`>
        """
        self.__updateMacroServer()
        self.__updatePools()
        motors = None
        amntgrp = self.__backend.getEnv('ActiveMntGrp', self.__macroServerName)
        fpool = self.__getActivePool(amntgrp)
        if fpool:
            motors = PoolUtils.getMotorPositionAttributes(
                [fpool], self.mutedMotorFilters)
        motors = motors if motors else []
        return motors

    def components(self):
        """ provides selected components

        :returns: list of available selected components
        :rtype: :obj:`list` <:obj:`str`>
        """
        cps = json.loads(self.__selector["ComponentSelection"])
        ads = json.loads(self.__selector["DataSourceSelection"])
        dss = [ds for ds in ads if ads[ds]]
        acp = self.__selector.configCommand("availableComponents") or []
        res = []
        if isinstance(cps, dict):
            res = [cp for cp in cps.keys() if cps[cp]]
            for ds in dss:
                if ds in acp:
                    res.append(ds)
        return res

    def preselectedComponents(self):
        """ provides preselected components

        :returns: list of available preselected components
        :rtype: :obj:`list` <:obj:`str`>
        """
        cps = json.loads(self.__selector["ComponentPreselection"])
        if isinstance(cps, dict):
            return [cp for cp in cps.keys() if cps[cp]]
        else:
            return []

    def preselectedDataSources(self):
        """ provides preselected datasources

        :returns: list of available preselected components
        :rtype: :obj:`list` <:obj:`str`>
        """
        cps = json.loads(self.__selector["DataSourcePreselection"])
        if isinstance(cps, dict):
            return [cp for cp in cps.keys() if cps[cp]]
        else:
            return []

    def cpdescription(self, full=False):
        """ provides description of components

        :param full: if True describes all available ones are taken
                     otherwise selectect, preselected and mandatory
        :type full: :obj:`bool`
        :returns: description of required components
        :rtype: [:obj:`dict` <:obj:`str`, :obj:`dict` <:obj:`str`, \
                 :obj:`list` <(:obj:`str`, :obj:`str`, :obj:`str`, \
                      :obj:`str`, :obj:`list` <:obj:`int`>)> > > ] or \
                [{"dsname": :obj:`str`, "strategy": :obj:`str`, \
                  "dstype": :obj:`str`, "record": :obj:`str`, \
                  "nxstype": :obj:`str`, "shape": :obj:`list` <:obj:`int`> , \
          "cpname": :obj:`str`}, ...]
        """
        self.__updateConfigServer()
        describer = Describer(self.__configServer, True)
        cp = None
        if not full:
            mcp = self.__selector.configCommand("mandatoryComponents") or []
            cp = list(
                set(self.components()) | set(self.preselectedComponents()) |
                set(mcp))
            res = describer.components(cp, 'STEP', '')
        else:
            res = describer.components(cp, '', '')
        return res

    def componentDataSources(self):
        """ provides a list of Component DataSources

        :returns: list of component datasources
        :rtype: :obj:`list` <:obj:`str`>
        """
        return self.__componentDataSources(self.cpdescription())

    def __componentDataSources(self, description=None):
        """ provides a list of Component DataSources

        :param description: component description
        :type description: :obj:`bool`
        :returns: list of component datasources
        :rtype: :obj:`list` <:obj:`str`>
        """
        if description is None:
            description = self.cpdescription()

        dds = set()

        for dss in description[0].values():
            if isinstance(dss, dict):
                for ds, params in dss.items():
                    for param in params:
                        if param and len(param) > 2:
                            if param[0] == 'STEP':
                                dds.add(ds)
        return list(dds)

    def __dataSources(self, compdatasources=None):
        """ provides selected datasources

        :param componentdatasources: component datasources
        :type componentdatasources: :obj:`list` <:obj:`str`>
        :returns: list of available selected datasources
        :rtype: :obj:`list` <:obj:`str`>
        """
        if compdatasources is None:
            compdatasources = self.__componentDataSources()
        if not isinstance(compdatasources, list):
            compdatasources = []
        dss = json.loads(self.__selector["DataSourceSelection"])
        if isinstance(dss, dict):
            return [ds for ds in dss.keys()
                    if dss[ds] and ds not in compdatasources]
        else:
            return []

    def dataSources(self):
        """ provides selected datasources

        :returns: list of available selected datasources
        :rtype: :obj:`list` <:obj:`str`>
        """
        return self.__dataSources()

    def deleteProfile(self, name):
        """ deletes mntgrp

        :param name: mntgrp name
        :type name: :obj:`str`
        """
        self.__updatePools()
        if self.__backend.supportsMntGrps:
            for pool in self.__pools:
                mntgrps = PoolUtils.getElementNames(
                    [pool], 'MeasurementGroupList')
                if name in mntgrps:
                    self.__backend.deleteMntGrp(pool, name)
        amntgrp = self.__backend.getEnv(
            'ActiveMntGrp', self.__macroServerName)
        if amntgrp == name:
            self.__backend.usetEnv(
                "ActiveMntGrp", self.__macroServerName)
        inst = self.__selector.setConfigInstance()
        if name in (TangoUtils.command(inst, "availableSelections") or []):
            inst.deleteSelection(name)

    def updateProfile(self, sync=False, resetDoor=False):
        """ sets active measurement group from components and
        import setting from active measurement


        :param sync: make profile and mntgrp synchronization
        :type sync: :obj:`bool`
        :param sync: reset door device name flag
        :type sync: :obj:`bool`
        :returns: json dictionary with mntgrp configuration information
        :rtype: :obj:`str`
        """
        if not self.__backend.supportsMntGrps:
            return self.__updateProfileWithoutMntGrp(resetDoor)
        self.syncPoolElements()
        mcp = self.__selector.configCommand("mandatoryComponents") or []
        components = list(
            set(self.components()) | set(self.preselectedComponents()) |
            set(mcp))

        self.__updateConfigServer()
        describer = Describer(self.__configServer, True)
        description = describer.components(components, '', '')
        componentdatasources = self.__componentDataSources(description)
        datasources = self.__dataSources(componentdatasources)
#        conf, mntgrp
        mginfo = self.__createMntGrpConf(
            datasources, componentdatasources, description)
        conf = mginfo['configuration']
        conf = Utils.stripMntGrpRuntimeKeys(
            self.__backend.setMntGrpConfiguration(mginfo['device'], conf))
        self.__selector['MntGrpConfiguration'] = conf
        mginfo['configuration'] = conf
        if resetDoor:
            self.__selector["Door"] = ""
        if sync:
            self.__setFromMntGrpConf(conf, componentdatasources)
        self.__selector.storeSelection()

        if self.mutedPreScanAttrFilters:
            mginfo['snapshot'] = PoolUtils.filterOutTango(
                mginfo['snapshot'], self.mutedPreScanAttrFilters)

        unique_snapshot = []
        unique_names = []
        for sn in mginfo['snapshot']:
            if sn[0] not in unique_names and \
               sn[1] not in unique_names:
                unique_names.append(sn[0])
                unique_names.append(sn[1])
                unique_snapshot.append(sn)
        mginfo['snapshot'] = unique_snapshot

        self.__backend.setEnvs(
            {'PreScanSnapshot': mginfo['snapshot'],
             'ActiveMntGrp': mginfo['alias']},
            self.__macroServerName
        )
        return conf

    def switchProfile(self, toActive=True):
        """ switchProfile to active measurement

        :param toActive: if False update the current profile
        :type toActive: :obj:`bool`
        """
        if toActive:
            ms = self.__selector.getMacroServer()
            amntgrp = self.__backend.getEnv('ActiveMntGrp', ms)
            if not toActive or amntgrp:
                self.__selector["MntGrp"] = amntgrp
        # datasources removed from pools are removed after the import
        # because the measurement group may still contain them
        self.fetchProfile(sync=True, syncPool=False)
        jconf = self.mntGrpConfiguration()
        self.__updateConfigServer()
        changed = self.__setFromMntGrpConf(jconf)
        if self.syncPoolElements() or changed:
            self.__selector.storeSelection()

    def __updateProfileWithoutMntGrp(self, resetDoor=False):
        """ stores the profile for backends without measurement groups

        :param resetDoor: reset door device name flag
        :type resetDoor: :obj:`bool`
        :returns: empty json dictionary
        :rtype: :obj:`str`
        """
        self.__updateMacroServer()
        if resetDoor:
            self.__selector["Door"] = ""
        self.__selector.storeSelection()
        self.__backend.setEnvs(
            {"ActiveMntGrp": self.__selector["MntGrp"]},
            self.__macroServerName)
        if self.__backend.selectsChannels:
            channels, datasources = self.__selectedChannels()
            if self.__backend.dataSourceTypes:
                self.__backend.selectDataSources(
                    self.__macroServerName, self.__selector["MntGrp"],
                    datasources)
            self.__backend.selectChannels(
                self.__macroServerName, self.__selector["MntGrp"],
                channels)
        return "{}"

    def __selectedChannels(self):
        """ provides selected channels of the scan system,
            i.e. selected datasources and STEP datasources of the selected
            components which are channels of the backend,
            and XML definitions of the other selected STEP datasources
            of :attr:`dataSourceTypes` of the backend

        :returns: ordered channel names, datasource descriptions
                  by datasource names, i.e. dictionaries with ``xml``
                  definitions, ``nxtype`` NeXus types and ``rank``
        :rtype: (:obj:`list` <:obj:`str`>,
                 :obj:`dict` <:obj:`str`, :obj:`dict`>)
        """
        self.__updatePools()
        available = set(PoolUtils.getElementNames(
            self.__pools, "AcqChannelList"))
        mcp = self.__selector.configCommand("mandatoryComponents") or []
        components = list(
            set(self.components()) | set(self.preselectedComponents()) |
            set(mcp))
        self.__updateConfigServer()
        describer = Describer(self.__configServer, True)
        description = describer.components(components, '', '')
        selected = set(self.__dataSources(
            self.__componentDataSources(description)))
        channels = set(selected)
        steps = set(selected)
        fields = {}
        for grp in description:
            for dss in grp.values():
                for ds, params in dss.items():
                    for param in params:
                        if param and len(param) > 2 and \
                           param[0] == 'STEP':
                            ds = Utils.tostr(ds)
                            steps.add(ds)
                            if param[1] in ['TANGO', 'CLIENT']:
                                channels.add(ds)
                            if ds not in fields:
                                fields[ds] = {
                                    "nxtype": (param[3]
                                               if len(param) > 3 else None),
                                    "rank": (len(param[4])
                                             if len(param) > 4 and param[4]
                                             else 0)}
        channels &= available
        ordered = [ch for ch in json.loads(self.__selector["OrderedChannels"])
                   if ch in channels]
        ordered.extend(sorted(channels - set(ordered)))
        datasources = {}
        if self.__backend.dataSourceTypes:
            datasources = self.__dataSourceDescriptions(
                sorted(steps - available), fields)
        return ordered, datasources

    def __dataSourceDescriptions(self, names, fields):
        """ provides descriptions of datasources of
            :attr:`dataSourceTypes` of the backend

        :param names: datasource names
        :type names: :obj:`list` <:obj:`str`>
        :param fields: NeXus types and ranks of the datasource fields
        :type fields: :obj:`dict` <:obj:`str`, :obj:`dict`>
        :returns: datasource descriptions by datasource names,
                  i.e. dictionaries with ``xml`` definitions,
                  ``nxtype`` NeXus types and ``rank``
        :rtype: :obj:`dict` <:obj:`str`, :obj:`dict`>
        """
        if not names:
            return {}
        available = set(TangoUtils.command(
            self.__configServer, "availableDataSources") or [])
        names = [name for name in names if name in available]
        if not names:
            return {}
        xmls = TangoUtils.command(
            self.__configServer, "dataSources", names) or []
        datasources = {}
        for name, xml in zip(names, xmls):
            dstype = Utils.dataSourceType(xml)
            if dstype in self.__backend.dataSourceTypes:
                field = fields.get(name) or {}
                datasources[name] = {
                    "xml": Utils.tostr(xml),
                    "nxtype": field.get("nxtype"),
                    "rank": field.get("rank") or 0,
                }
        return datasources

    def mntGrpConfiguration(self):
        """ provides configuration of mntgrp

        :returns: string with mntgrp configuration
        :rtype: :obj:`str`
        """
        if not self.__backend.supportsMntGrps:
            return "{}"
        self.__updatePools()
        self.__updateMacroServer()
        mntGrpName = self.__selector["MntGrp"]
        fullname = Utils.tostr(PoolUtils.getMntGrpName(
            self.__pools, mntGrpName))
        if not fullname:
            return "{}"
        return Utils.stripMntGrpRuntimeKeys(
            self.__backend.mntGrpConfiguration(fullname))

    def isMntGrpUpdated(self):
        """ check if active measurement group was changed

        :returns: True if it is different to the current setting
        :rtype: :obj:`bool`
        """
        if not self.__backend.supportsMntGrps:
            return True
        mcp = self.__selector.configCommand("mandatoryComponents") or []
        components = list(
            set(self.components()) | set(self.preselectedComponents()) |
            set(mcp))

        self.__updateConfigServer()
        describer = Describer(self.__configServer, True)
        description = describer.components(components, '', '')
        componentdatasources = self.__componentDataSources(description)
        datasources = self.__dataSources(componentdatasources)
        mgconf = json.loads(self.mntGrpConfiguration())

        state = self.__selector.get()
        amg = self.__backend.getEnv('ActiveMntGrp', self.__macroServerName)

        mginfo = self.__createMntGrpConf(
            datasources, componentdatasources, description)
        llconf = mginfo["configuration"]

        llconf = self.__backend.testMntGrpConfiguration(
            mginfo['device'], llconf)

        amg2 = self.__backend.getEnv('ActiveMntGrp', self.__macroServerName)
        if amg != amg2:
            self.__backend.setEnv(
                'ActiveMntGrp', Utils.tostr(amg), self.__macroServerName)
        state2 = self.__selector.get()
        if json.dumps(state) != json.dumps(state2):
            self.__selector.set(state)

        lsconf = json.loads(Utils.stripMntGrpRuntimeKeys(llconf))
        return Utils.compareDict(mgconf, lsconf)

    def importMntGrp(self):
        """ import setting from active measurement
        """
        self.__updateMacroServer()
        self.__updateConfigServer()
        jconf = self.mntGrpConfiguration()
        if self.__setFromMntGrpConf(jconf):
            self.__selector.storeSelection()

    def __addPreselectedComponents(self, components):
        """ add preselected components to set of given components

        :param components: new selection preselected components
        :type components: :obj:`list` <:obj:`str`>
        """
        if not self.__macroServerName:
            self.__updateMacroServer()
        snpds = {}
        tangods, poolmotors = self.__preselectionSources()
        mydsg = {}
        jds = self.createDataSources(tangods, mydsg)

        # the names of the datasources of the sources, e.g. an existing
        # datasource with the source as its client, not the channel names
        def dsname(ds):
            return self.__sourceName(ds, jds)

        # an existing preselection is reset only for the datasources of the
        # channel names or created here, not for other found datasources,
        # e.g. of the user
        names = dict((ds[0], ds[2]) for ds in tangods)
        own = set(names) | set(self.__createdDataSources)
        descriptions = self.__lastDescriptions

        def isown(ds):
            # also the <name>_<N> copies of earlier preselections, i.e.
            # TANGO datasources with the record of the channel source as
            # NXSRecSelector creates them, not other ones of the user
            if ds in own:
                return True
            head, sep, tail = ds.rpartition("_")
            if not sep or not tail.isdigit() or head not in names:
                return False
            js = descriptions.get(ds) or {}
            return js.get("dstype") == "TANGO" and \
                not js.get("clients") and \
                Utils.sourceMatch(names[head], js.get("record"))
        # datasources of the pool motors
        poolds = [dsname(mt) for mt in poolmotors]
        snpds = dict([(dsname(ds), False) for ds in tangods])
        jpcps = json.loads(self.__selector["ComponentPreselection"])
        jpdss = json.loads(self.__selector["DataSourcePreselection"])
        predss = set(json.loads(self.__selector["PreselectingDataSources"]))
        changed = False
        for cp in components:
            if cp not in jpcps.keys():
                jpcps[cp] = False
        cps = set(self.__selector.configCommand("mandatoryComponents")
                  or []) | set(list(jpcps.keys()))

        describer = Describer(self.__configServer, True)
        description = describer.components(list(cps), '', '')
        for cp, dss in description[0].items():
            if isinstance(dss, dict):
                cpdss = set()
                fdss = set()
                for ds, params in dss.items():
                    for param in params:
                        if param and len(param) > 2:
                            if param[0] in ['INIT', 'FINAL']:
                                if param[1] == 'TANGO' or ds in predss:
                                    cpdss.add(ds)
                                    if ds in snpds.keys():
                                        fdss.add(ds)

                if fdss:
                    if not (cpdss - fdss):
                        if cp in jpcps.keys() and jpcps[cp] is False:
                            jpcps[cp] = None
                        for ds in fdss:
                            if ds not in poolds:
                                snpds[ds] = True
        for ds, val in snpds.items():
            if val is not True and (ds not in jpdss or isown(ds)):
                jpdss[ds] = None
        pcps = json.dumps(jpcps)
        pdss = json.dumps(jpdss)
        if pcps != self.__selector["ComponentPreselection"]:
            self.__selector["ComponentPreselection"] = pcps
            changed = True
        if pdss != self.__selector["DataSourcePreselection"]:
            self.__selector["DataSourcePreselection"] = pdss
            changed = True
        return changed

    def fetchProfile(self, sync=False, syncPool=True):
        """ fetches the profile configuration

        :param sync: sync snapshot or motor positions
        :type sync: :obj:`bool`
        :param syncPool: remove datasources removed from pools,
                         see :meth:`syncPoolElements`
        :type syncPool: :obj:`bool`
        """
        self.__updateConfigServer()
        if self.__selector.fetchSelection() is False:
            avmg = self.availableMntGrps()
            if self.__selector["MntGrp"] in avmg:
                self.__selector.deselect()
                self.importMntGrp()
                if self.__syncsnapshot or \
                        self.__writepoolmotorpositions or \
                        self.writeallmotorpositions:
                    self.__addPreselectedComponents(
                        self.defaultPreselectedComponents)
                self.__selector.resetPreselectedComponents(
                    self.defaultPreselectedComponents)
                if self.checkdescription:
                    self.__selector.preselect()
                # preselect() stores the profile only if it changes it
                self.__selector.storeSelection()
        elif sync and (self.__syncsnapshot
                       or self.__writepoolmotorpositions
                       or self.writeallmotorpositions):
            changed = self.__addPreselectedComponents(
                self.defaultPreselectedComponents)
            if changed:
                if self.checkdescription:
                    self.__selector.preselect()
                # preselect() stores the profile only if it changes it
                self.__selector.storeSelection()
        if syncPool and self.syncPoolElements():
            self.__selector.storeSelection()

    def __poolElementNames(self):
        """ provides names of elements of all pools

        :returns: element names or None if a pool cannot be read
        :rtype: :obj:`set` <:obj:`str`>
        """
        try:
            if not self.__selector.allPoolsAvailable():
                logger.warning(
                    "SyncPoolDataSources: not all pools are available")
                return None
            self.__updatePools()
        except Exception as e:
            logger.warning(
                "SyncPoolDataSources: pools cannot be found: %s" % str(e))
            return None
        if not self.__pools:
            return None
        names = set()
        for pool in self.__pools:
            try:
                if hasattr(pool, "get_attribute_list"):
                    attrs = set(pool.get_attribute_list())
                else:
                    attrs = set(la for la in POOL_ELEMENT_LISTS
                                if hasattr(pool, la))
                for listattr in POOL_ELEMENT_LISTS:
                    if listattr not in attrs:
                        continue
                    for elm in getattr(pool, listattr) or []:
                        if not elm:
                            continue
                        name = json.loads(elm).get("name")
                        if name:
                            names.add(Utils.tostr(name))
            except Exception as e:
                logger.warning(
                    "SyncPoolDataSources: elements of %s cannot be read: %s"
                    % (getattr(pool, "name", lambda: pool)(), str(e)))
                return None
        return names

    def syncPoolElements(self):
        """ removes datasources of the profile which have been removed from
        pools, if :attr:`syncPoolDataSources` is set

        Only datasources which were pool elements at the previous
        synchronization are removed, i.e. the pool elements of the profile
        are recorded in the ``__poolelements__`` channel property.
        If the master timer is removed, the first remaining timer or
        the first available timer becomes the master timer.
        Nothing is removed if a pool cannot be read.

        :returns: True if the profile has been changed
        :rtype: :obj:`bool`
        """
        if not self.syncPoolDataSources or \
           not self.__backend.supportsMntGrps:
            return False
        names = self.__poolElementNames()
        if names is None:
            logger.warning(
                "SyncPoolDataSources: pools cannot be read, "
                "the profile is not synchronized")
            return False
        sel = self.__selector
        values = {}
        original = {}
        for var in DATASOURCE_LISTS + DATASOURCE_DICTS + \
                ["ChannelProperties"]:
            try:
                values[var] = json.loads(sel[var] or "null")
            except Exception:
                values[var] = None
            original[var] = json.dumps(values[var], sort_keys=True)
        for var in DATASOURCE_LISTS:
            if not isinstance(values[var], list):
                values[var] = []
        for var in DATASOURCE_DICTS + ["ChannelProperties"]:
            if not isinstance(values[var], dict):
                values[var] = {}
        props = values["ChannelProperties"]
        chprops = dict(
            (pname, pvalue) for pname, pvalue in props.items()
            if not str(pname).startswith("__") and isinstance(pvalue, dict))

        known = set(props.get(POOL_ELEMENTS_KEY) or [])
        stale = known - names
        if stale:
            for var in DATASOURCE_DICTS:
                for name in stale:
                    values[var].pop(name, None)
            timers = values["Timer"]
            for var in DATASOURCE_LISTS:
                values[var] = [ds for ds in values[var] if ds not in stale]
            for pvalue in chprops.values():
                for name in stale:
                    pvalue.pop(name, None)
            if timers and not values["Timer"]:
                avtimers = PoolUtils.getTimers(
                    self.__pools, self.timerFilters)
                if avtimers:
                    values["Timer"] = [avtimers[0]]
                    logger.warning(
                        "SyncPoolDataSources: the timer %s is replaced "
                        "by %s" % (timers[0], avtimers[0]))
                else:
                    logger.warning(
                        "SyncPoolDataSources: the timer %s is removed, "
                        "no other timer is available" % timers[0])
            logger.warning(
                "SyncPoolDataSources: %s removed from pools %s removed "
                "from the profile '%s'"
                % (", ".join(sorted(stale)),
                   "is" if len(stale) == 1 else "are", sel["MntGrp"]))

        # pool elements of the profile for the next synchronization
        referenced = set()
        for var in DATASOURCE_LISTS + DATASOURCE_DICTS:
            referenced.update(Utils.tostr(ds) for ds in values[var])
        for pvalue in chprops.values():
            referenced.update(Utils.tostr(ds) for ds in pvalue.keys())
        record = sorted(referenced & names)
        if record:
            props[POOL_ELEMENTS_KEY] = record
        else:
            props.pop(POOL_ELEMENTS_KEY, None)

        changed = False
        for var, value in values.items():
            if json.dumps(value, sort_keys=True) != original[var]:
                sel[var] = json.dumps(value)
                changed = True
        return changed

    def __createMntGrpConf(self, datasources,
                           componentdatasources, description):
        """ sets active measurement group from components

        :param components:  component list
        :type components: :obj:`list` <:obj:`int`>
        :param datasources: datasource list
        :type datasources: :obj:`list` <:obj:`int`>
        :param componentdatasources: component datasource list
        :type componentdatasources: :obj:`list` <:obj:`int`>
        :param description: component description
        :type description: [:obj:`dict` <:obj:`str`, :obj:`dict` <:obj:`str`, \
            :obj:`list` <(:obj:`str`, :obj:`str`, :obj:`str`, \
            :obj:`str`, :obj:`list` <:obj:`int`>)> > > ]
        :returns: dictionary of MntGrp configuration and MntGrp Device name
        :rtype: {"alias": :obj:`str` , "device": :obj:`str` , \
            "configuration": :obj:`str` ,  \
            "snapshot": :obj:`list` <(:obj:`str` , :obj:`str` )>}
        """
        self.__updatePools()
        self.__updateMacroServer()
        cnf = {}
        cnf['controllers'] = {}
        cnf['description'] = "Measurement Group"
        cnf['label'] = ""

        dontdisplay = set(json.loads(self.__selector["UnplottedComponents"]))

        ltimers = set()
        timer = self.__prepareTimers(cnf, ltimers)
        aliases, snapshot = self.__fetchChannels(
            datasources, componentdatasources,
            dontdisplay, set(ltimers) | set([timer]), description)
        mfullname = self.__prepareMntGrp(cnf, timer)

        index = 0
        fullnames = PoolUtils.getFullDeviceNames(self.__pools, aliases)
        sources = PoolUtils.getChannelSources(self.__pools, aliases)
        props = json.loads(self.__selector["ChannelProperties"])
        synchronizer = props["synchronizer"] \
            if "synchronizer" in props.keys() else {}
        triggergatefname = props["__triggergatedict__"] \
            if "__triggergatedict__" in props.keys() else {}
        synchronization = props["synchronization"] \
            if "synchronization" in props.keys() else {}
        valuerefenabled = props["value_ref_enabled"] \
            if "value_ref_enabled" in props.keys() else {}
        valuerefpattern = props["value_ref_pattern"] \
            if "value_ref_pattern" in props.keys() else {}
        conditioning = props["conditioning"] \
            if "conditioning" in props.keys() else {}
        instrument = props["instrument"] \
            if "instrument" in props.keys() else {}
        nexus_path = props.get("nexus_path") or {}
        data_units = props.get("data_units") or {}
        plot_type = props.get("plot_type") or {}
        normalization = props["normalization"] \
            if "normalization" in props.keys() else {}
        output = props["output"] \
            if "output" in props.keys() else {}
        tchannels = set(PoolUtils.getElementNames(
            self.__pools, 'ExpChannelList',
            ['CTExpChannel', 'OneDExpChannel', 'TwoDExpChannel']))
        tchannels = tchannels | ltimers
        if self.masterTimerFirst and timer and timer in aliases:
            index = 1
        for al in aliases:
            if self.masterTimerFirst and al == timer:
                curindex = index
                index = 0
            triggergatename = synchronizer[al] \
                if al in synchronizer.keys() else None
            triggergatedev = triggergatefname.get(
                triggergatename, triggergatename)
            index = self.__addDevice(
                al, dontdisplay, cnf,
                al if al in tchannels else timer, index,
                fullnames, sources,
                triggergatedev,
                int(synchronization[al]) if al in synchronization.keys()
                else None,
                valuerefenabled[al]
                if al in valuerefenabled.keys() else None,
                valuerefpattern[al]
                if al in valuerefpattern.keys() else None,
                conditioning[al]
                if al in conditioning.keys() else u'',
                instrument[al]
                if al in instrument.keys() else None,
                normalization[al]
                if al in normalization.keys() else 0,
                output[al]
                if al in output.keys() else True,
                nexus_path.get(al) or u'',
                data_units.get(al) or u'',
                plot_type.get(al),
            )
            if self.masterTimerFirst and al == timer:
                index = curindex
        conf = json.dumps(cnf)

        mginfo = {
            "alias": Utils.tostr(cnf['label']),
            "device": mfullname,
            "configuration": Utils.tostr(conf),
            "snapshot": snapshot
        }
        return mginfo

    def __setFromMntGrpConf(self, jconf, compdatasources=None):
        """ import setting from active measurement

        :param jconf: json with mntgrp configuration
        :type jconf: :obj:`str`
        :param componentdatasources: component datasources
        :type componentdatasources: :obj:`list` <:obj:`int`>
        :returns: if profile has been changed
        :rtype: :obj:`bool`
        """
        self.__updatePools()
        conf = json.loads(jconf)
        otimers = None
        ochs = None
        timers = {}
        idch = {}

        dsg = json.loads(self.__selector["DataSourceSelection"])
        hel = set(json.loads(self.__selector["UnplottedComponents"]))
        props = json.loads(self.__selector["ChannelProperties"])
        # synchronizer = props["synchronizer"] \
        #     if "synchronizer" in props.keys() else {}
        synchronizer = {}
        # synchronization = props["synchronization"] \
        #     if "synchronization" in props.keys() else {}
        triggergatefname = props["__triggergatedict__"] \
            if "__triggergatedict__" in props.keys() else {}
        ftg = {v: k for k, v in triggergatefname.items()}
        synchronization = {}
        valuerefenabled = {}
        valuerefpattern = {}
        conditioning = {}
        instrument = {}
        nexus_path = {}
        data_units = {}
        plot_type = {}
        normalization = {}
        output = {}
        # the selected datasources of the profile, preferred for the
        # channels, before they are cleared
        selected = [ds for ds, sel in dsg.items() if sel]
        self.__clearChannels(dsg, hel, compdatasources)

        # fill in dsg, timers hel
        if "controllers" in conf.keys() and \
           (not self.masterTimer or "timer" in conf.keys()):
            avtimers = PoolUtils.getTimers(self.__pools, self.timerFilters)
            tangods = self.__readChannels(
                conf, timers, dsg, hel, synchronizer, synchronization, idch,
                valuerefenabled, valuerefpattern, conditioning, instrument,
                normalization, output, nexus_path, data_units, plot_type
            )
            self.__readTangoChannels(
                conf, tangods, dsg, hel, synchronizer, synchronization,
                nexus_path=nexus_path, data_units=data_units,
                plot_type=plot_type, selected=selected)
            otimers = self.__reorderTimers(conf, timers, dsg, hel, avtimers)
            ochs = self.__reorderChannels(idch)

        synchronizer = {k: (ftg.get(v, v)) for k, v in synchronizer.items()}
        props["synchronizer"] = synchronizer
        props["synchronization"] = synchronization
        props["value_ref_enabled"] = valuerefenabled
        props["value_ref_pattern"] = valuerefpattern
        props["conditioning"] = conditioning
        props["instrument"] = instrument
        # nexus_path and data_units are also used by datasources outside
        # the measurement group, so they are updated and not replaced
        for pname, pvalues in [("nexus_path", nexus_path),
                               ("data_units", data_units)]:
            if pvalues:
                if not isinstance(props.get(pname), dict):
                    props[pname] = {}
                props[pname].update(pvalues)
        props["normalization"] = normalization
        props["output"] = output
        if plot_type or "plot_type" in props:
            # profiles without plot types are not changed
            props["plot_type"] = plot_type

        changed = False
        jdsg = json.dumps(dsg)
        if self.__selector["DataSourceSelection"] != jdsg:
            self.__selector["DataSourceSelection"] = jdsg
            changed = True

        jprops = json.dumps(props)
        if self.__selector["ChannelProperties"] != jprops:
            self.__selector["ChannelProperties"] = jprops
            changed = True

        if set(json.loads(self.__selector["UnplottedComponents"])) != hel:
            self.__selector["UnplottedComponents"] = json.dumps(list(hel))
            changed = True

        if otimers is not None:
            jtimers = json.dumps(otimers)
            if self.__selector["Timer"] != jtimers:
                self.__selector["Timer"] = jtimers
                changed = True
        if ochs is not None:
            jochs = json.dumps(ochs)
            if self.__selector["OrderedChannels"] != jochs:
                self.__selector["OrderedChannels"] = jochs
                changed = True
        if self.__selector["MntGrp"] not in \
           self.__configServer.availableSelections():
            changed = True
        return changed

    def __clearChannels(self, dsg, hel, compdatasources=None):
        """ clears profile channels

        :param dsg: datasource selection dictionary
        :type dsg: :obj:`dict` <:obj:`str`, :obj:`bool` or `None`>
        :param hel: list of hidden elements
        :type hel: :obj:`list` <:obj:`str`>
        :param componentdatasources: component datasources
        :type componentdatasources: :obj:`list` <:obj:`int`>
        """
        if self.__syncmntgrp:
            channels = list(dsg.keys())
            for ch in channels:
                dsg[ch] = False
                if ch in hel:
                    hel.remove(ch)
            return

        if compdatasources is None:
            compdatasources = self.componentDataSources()
        describer = Describer(self.__configServer, True)
        ads = TangoUtils.command(self.__configServer, "availableDataSources")
        dsres = describer.dataSources(ads, 'TANGO')[0]
        tangods = [Utils.tostr(dsr.name) for dsr in dsres.values()
                   if dsr.name not in compdatasources]
        channels = set(
            PoolUtils.getElementNames(self.__pools, 'ExpChannelList') or [])
        channels.update(set(tangods))

        for ch in channels:
            if ch in dsg.keys():
                dsg[ch] = False
            if ch in hel:
                hel.remove(ch)

    def __readChannels(self, conf, timers, dsg, hel, synchronizer,
                       synchronization, idch=None, valuerefenabled=None,
                       valuerefpattern=None, conditioning=None,
                       instrument=None,
                       normalization=None, output=None,
                       nexus_path=None, data_units=None, plot_type=None
                       ):
        """ reads channels from mntgrp configutation

        :param conf: mntgrp configuration
        :type jconf: :obj:`str`
        :param timers: timer dictionary
        :type timers: :obj:`dict` <:obj:`str`, :obj:`str`>
        :param dsg: datasource selection dictionary
        :type dsg: :obj:`dict` <:obj:`str`, :obj:`bool` or `None`>
        :param hel: list of hidden elements
        :type hel: :obj:`list` <:obj:`str`>
        :param synchronizer: channel synchronizer, default = 'software'
        :type synchronizer: :obj:`dict` <:obj:`str`, :obj:`str`>
        :param synchronization: channel synchronization,
                i.e. Trigger=0, Gate=1, Start=2
        :type synchronization: :obj:`dict` <:obj:`str`, :obj:`int`>
        :param idch: index channels
        :type idch: :obj:`dict` <:obj:`int`, :obj:`str`>
        :param valuerefenabled: channel value ref enabled
        :type valuerefenabled: :obj:`dict` <:obj:`int`, :obj:`bool`>
        :param valuerefpattern: channel value ref pattern
        :type valuerefpattern: :obj:`dict` <:obj:`int`, :obj:`str`>
        :param conditioning: channel conditioning
        :type conditioning: :obj:`dict` <:obj:`int`, :obj:`str`>
        :param instrument: channel instrument
        :type instrument: :obj:`dict` <:obj:`int`, :obj:`str`>
        :param normalization: channel normalization
        :type normalization: :obj:`dict` <:obj:`int`, :obj:`str`>
        :param output: channel output
        :type output: :obj:`dict` <:obj:`int`, :obj:`str`>
        :param nexus_path: channel nexus path
        :type nexus_path: :obj:`dict` <:obj:`int`, :obj:`str`>
        :param data_units: channel data units
        :type data_units: :obj:`dict` <:obj:`int`, :obj:`str`>
        :param plot_type: channel plot types different from default ones
        :type plot_type: :obj:`dict` <:obj:`int`, :obj:`int`>
        :returns: tango datasources list with elements (name, label, source)
        :rtype: :obj:`list` < [:obj:`str` , :obj:`str` , :obj:`str` ] >
        """
        tangods = []
        if self.masterTimer:
            timers[conf["timer"]] = ''
        for ctrlname, ctrl in conf["controllers"].items():
            if 'units' in ctrl.keys() and \
                    '0' in ctrl['units'].keys():
                uctrl = ctrl['units']['0']
            else:
                uctrl = ctrl
            if 'timer' in uctrl.keys():
                timers[uctrl['timer']] = ''
            if 'channels' in uctrl.keys():
                for ch in uctrl['channels'].values():
                    if ctrlname == "__tango__" or \
                      ('_controller_name' in ch.keys() and
                       ch['_controller_name'] == '__tango__'):
                        tangods.append(
                            [ch['name'], ch['label'], ch["source"]])
                    else:
                        dsg[ch['name']] = True
                        if not bool(ch['plot_type']):
                            hel.add(ch['name'])
                        elif ch['name'] in hel:
                            hel.remove(ch['name'])
                        if idch is not None and 'index' in ch:
                            idch[int(ch["index"])] = ch['name']
                        if valuerefenabled is not None and \
                                'value_ref_enabled' in ch and \
                                ch["value_ref_enabled"] is not None:
                            # print("GET R", ch['name'],
                            #       ch["value_ref_enabled"],
                            #       bool(ch["value_ref_enabled"]))
                            valuerefenabled[ch['name']] = \
                                bool(ch["value_ref_enabled"])
                        if valuerefpattern is not None and \
                                'value_ref_pattern' in ch and \
                                ch["value_ref_pattern"] is not None:
                            # print("GET R", ch['name'],
                            #  ch["value_ref_pattern"])
                            valuerefpattern[ch['name']] = \
                                ch["value_ref_pattern"]
                        if conditioning is not None and \
                                'conditioning' in ch and \
                                ch["conditioning"] is not None and \
                                ch["conditioning"] != u"":
                            conditioning[ch['name']] = \
                                ch["conditioning"]
                        if instrument is not None and \
                                'instrument' in ch and \
                                ch["instrument"] is not None:
                            instrument[ch['name']] = \
                                ch["instrument"]
                        self.__readPathUnits(
                            ch, ch['name'], nexus_path, data_units)
                        self.__readPlotType(ch, ch['name'], plot_type)
                        if normalization is not None and \
                                'normalization' in ch and \
                                ch["normalization"] is not None \
                                and ch["normalization"] != 0:
                            normalization[ch['name']] = \
                                ch["normalization"]
                        if output is not None and \
                                'output' in ch and \
                                ch["output"] is not None and \
                                ch["output"] is not True:
                            output[ch['name']] = \
                                ch["output"]
                        if 'synchronizer' in ctrl \
                           and ctrl['synchronizer'].lower() != 'software':
                            synchronizer[ch['name']] = ctrl['synchronizer']
                        if 'synchronization' in ctrl \
                           and ctrl['synchronization'] != 0:
                            synchronization[ch['name']] = \
                                ctrl['synchronization']
        return tangods

    @classmethod
    def __readPathUnits(cls, ch, name, nexus_path=None, data_units=None):
        """ reads nexus_path and data_units of a mntgrp channel,
        i.e. values set in the profile, without empty or default ones

        :param ch: mntgrp channel configuration
        :type ch: :obj:`dict` <:obj:`str`, `any`>
        :param name: channel name in the profile
        :type name: :obj:`str`
        :param nexus_path: channel nexus path
        :type nexus_path: :obj:`dict` <:obj:`int`, :obj:`str`>
        :param data_units: channel data units
        :type data_units: :obj:`dict` <:obj:`int`, :obj:`str`>
        """
        if nexus_path is not None and ch.get("nexus_path"):
            nexus_path[name] = ch["nexus_path"]
        if data_units is not None and \
                ch.get("data_units") not in DEFAULT_UNITS:
            data_units[name] = ch["data_units"]

    @classmethod
    def __readPlotType(cls, ch, name, plot_type=None):
        """ reads plot_type of a mntgrp channel if it is not the default
        plot type of the channel shape

        :param ch: mntgrp channel configuration
        :type ch: :obj:`dict` <:obj:`str`, `any`>
        :param name: channel name in the profile
        :type name: :obj:`str`
        :param plot_type: channel plot types
        :type plot_type: :obj:`dict` <:obj:`int`, :obj:`int`>
        """
        if plot_type is None:
            return
        try:
            ptype = int(ch.get("plot_type") or 0)
        except (TypeError, ValueError):
            return
        if ptype not in PLOT_TYPES:
            return
        shape = ch.get("shape")
        if not isinstance(shape, list):
            try:
                shape = [0] * int(ch.get("ndim") or 0)
            except (TypeError, ValueError):
                shape = []
        if ptype != cls.plotSettings(shape)[0]:
            plot_type[name] = ptype

    @classmethod
    def plotSettings(cls, shape, hidden=False, plottype=None):
        """ provides plot settings of a mntgrp channel

        :param shape: channel shape
        :type shape: :obj:`list` <:obj:`int`>
        :param hidden: if the channel is not plotted
        :type hidden: :obj:`bool`
        :param plottype: plot type of channel properties, i.e. Spectrum (1)
                         or Image (2), the default one of the shape if None
        :type plottype: :obj:`int`
        :returns: (plot_type, plot_axes, ndim)
        :rtype: (:obj:`int`, :obj:`list` <:obj:`str`>, :obj:`int`)
        """
        shape = shape or []
        if hidden:
            return 0, [], len(shape)
        if len(shape) == 1:
            ptype, axes, ndim = 1, ['<idx>'], 1
        elif len(shape) == 2:
            ptype, axes, ndim = 2, ['<idx>', '<idx>'], 2
        else:
            ptype, axes, ndim = 1, ['<mov>'], 0
        try:
            plottype = int(plottype) if plottype is not None else None
        except (TypeError, ValueError):
            plottype = None
        if plottype in PLOT_TYPES and plottype != ptype:
            ptype = plottype
            if ptype == 1:
                # a spectrum of each point or a trend of the scan
                axes = ['<idx>'] if ndim == 1 else ['<mov>']
            else:
                # an image of each point or an image of the scan
                axes = ['<idx>', '<idx>'] if ndim == 2 else ['<mov>', '<idx>']
        return ptype, axes, ndim

    def __readTangoChannels(self, conf, tangods, dsg, hel, synchronizer,
                            synchronization, idch=None,
                            nexus_path=None, data_units=None,
                            plot_type=None, selected=None):
        """ reads Tango channels from mntgrp configutation

        :param conf: mntgrp configuration
        :type conf: :obj:`dict` <:obj:`str`, `any`>
        :param tangods: tango datasources list
                        with elements (name, label, source)
        :type tangods: :obj:`list` < [:obj:`str` , :obj:`str` , :obj:`str` ] >
        :param dsg: datasource selection dictionary
        :type dsg: :obj:`dict` <:obj:`str`, :obj:`bool` or `None`>
        :param synchronizer: channel synchronizer, default = 'software'
        :type synchronizer: :obj:`dict` <:obj:`str`, :obj:`str`>
        :param synchronization: channel synchronization, i.e. Trigger=0, Gate=1
        :type synchronization: :obj:`dict` <:obj:`str`, :obj:`int`>
        :param idch: index channels
        :type idch: :obj:`dict` <:obj:`int`, :obj:`str`>
        :param hel: list of hidden elements
        :type hel: :obj:`list` <:obj:`str`>
        :param nexus_path: channel nexus path
        :type nexus_path: :obj:`dict` <:obj:`int`, :obj:`str`>
        :param data_units: channel data units
        :type data_units: :obj:`dict` <:obj:`int`, :obj:`str`>
        :param plot_type: channel plot types different from default ones
        :type plot_type: :obj:`dict` <:obj:`int`, :obj:`int`>
        """
        if tangods and NXSTOOLS:
            # the channels of the measurement group only with the same
            # source, i.e. not by a client source, so that the measurement
            # group keeps its sources
            jds = self.createDataSources(tangods, dsg, clients=False,
                                         selected=selected)
            for ctrlname, ctrl in conf["controllers"].items():
                if 'units' in ctrl.keys() and \
                        '0' in ctrl['units'].keys():
                    uctrl = ctrl['units']['0']
                else:
                    uctrl = ctrl
                if 'channels' in uctrl.keys():
                    for ch in uctrl['channels'].values():
                        if ctrlname == "__tango__" or \
                          ('_controller_name' in ch.keys() and
                           ch['_controller_name'] == '__tango__'):
                            if ch["source"] in jds.keys():
                                name = jds[ch["source"]]
                                if not name:
                                    logger.warning(
                                        "ProfileManager: no datasource of "
                                        "the channel %s: the source %s is "
                                        "not a tango attribute" % (
                                            ch.get("name"), ch["source"]))
                                    continue
                                dsg[name] = True
                                if not bool(ch['plot_type']):
                                    hel.add(name)
                                elif name in hel:
                                    hel.remove(name)
                                if idch is not None and 'index' in ch:
                                    idch[int(ch["index"])] = ch['name']
                                self.__readPathUnits(
                                    ch, name, nexus_path, data_units)
                                self.__readPlotType(ch, name, plot_type)
                                if 'synchronizer' in ctrl and \
                                   ctrl['synchronizer'].lower() != 'software':
                                    synchronizer[name] = \
                                        ctrl['synchronizer']
                                if 'synchronization' in ctrl and \
                                   ctrl['synchronization'] != 0:
                                    synchronization[name] = \
                                        ctrl['synchronization']

    def __reorderTimers(self, conf, timers, dsg, hel, avtimers=None):
        """ reads timer aliases and reoder it according to mntgrp

        :param conf: mntgrp configuration
        :type conf: :obj:`dict` <:obj:`str`, `any`>
        :param timers: timer device name list
        :type timers: :obj:`list` <:obj:`str`>
        :param dsg: datasource selection dictionary
        :type dsg: :obj:`dict` <:obj:`str`, :obj:`bool` or `None`>
        :param hel: list of hidden elements
        :type hel: :obj:`list` <:obj:`str`>
        :param avtimers: available timers
        :type avtimers :obj:`list` <:obj:`str`>
        :returns: timer alias list
        :rtype: :obj:`list` <:obj:`str`>
        """
        dtimers = PoolUtils.getAliases(self.__pools, timers)
        avtimers = avtimers or []
        otimers = [tm for tm in dtimers.values() if tm in avtimers]
        if "timer" in conf and dtimers[conf["timer"]] in otimers:
            otimers.remove(dtimers[conf["timer"]])
            otimers.insert(0, dtimers[conf["timer"]])
        elif "timer" in conf and not otimers:
            otimers.insert(0, dtimers[conf["timer"]])

        tms = json.loads(self.__selector["Timer"])
        tms.extend(otimers)

        for tm in tms:
            if tm in hel:
                if tm in dsg.keys():
                    dsg[tm] = False
                    hel.remove(tm)
        return otimers

    def __reorderChannels(self, idch):
        """ reorder ordered channels

        :param idch: index channels
        :type idch: :obj:`dict` <:obj:`int`, :obj:`str`>
        :returns: new orderedchannels
        :rtype: :obj:`list` <:obj:`str`>
        """
        lindex = -1
        pchannels = None
        if hasattr(idch, "items"):
            pchs = json.loads(self.__selector["OrderedChannels"])
            pchannels = []
            for ch in pchs:
                if ch not in pchannels:
                    pchannels.append(ch)
            sidch = sorted(idch.items())
            for ind, name in sidch:
                if name not in pchannels:
                    lindex += 1
                    pchannels.insert(lindex, name)
                else:
                    oind = pchannels.index(name)
                    if oind < lindex:
                        pchannels.pop(oind)
                        pchannels.insert(lindex, name)
                    else:
                        lindex = oind

        return pchannels

    def __checkClientRecords(self, datasources, description):
        """ checks client records

        :param datasources: datasource list
        :type datasources: :obj:`list` <:obj:`str`>
        :param description: component description
        :type description: [:obj:`dict` <:obj:`str`, :obj:`dict` <:obj:`str`, \
            :obj:`list` <(:obj:`str`, :obj:`str`, :obj:`str`, \
            :obj:`str`, :obj:`list` <:obj:`int`>)> > > ]
        """

        describer = Describer(self.__configServer, True)
        frecords = PoolUtils.getFullDeviceNames(self.__pools)
        dsres = describer.dataSources(
            set(datasources) - set(frecords.keys()), 'CLIENT')[0]
        records = [Utils.tostr(dsr.record) for dsr in dsres.values()]

        for grp in description:
            for dss in grp.values():
                for dsrs in dss.values():
                    for dsr in dsrs:
                        if dsr[1] == 'CLIENT':
                            records.append(Utils.tostr(dsr[2]))

        urecords = list(json.loads(self.__selector["UserData"]).keys())
        precords = list(frecords.values())
        missing = sorted(set(records)
                         - set(DEFAULT_RECORD_KEYS)
                         - set(self.clientRecordKeys)
                         - set(urecords)
                         - set(precords))
        if missing:
            raise Exception(
                "User Data not defined %s\n"
                "Please set it with the `nxsetudata` macro, "
                "the `nxselector` gui or the NXSRecSelector tango server"
                % Utils.tostr(missing))

    def __getActivePool(self, mntgrp=None):
        """ get the active pool

        :param mntgrp: current mntgrp
        :type mntgrp: :obj:`str`
        :returns: active pool proxy
        :rtype: :obj:`tango.DeviceProxy`:
        """
        apool = []
        lpool = [None, 0]
        fpool = None
        for pool in self.__pools:
            if not fpool:
                fpool = pool
            mntgrps = PoolUtils.getElementNames([pool], 'MeasurementGroupList')
            if mntgrp in mntgrps:
                if not apool:
                    fpool = pool
                apool.append(pool)
            if lpool[1] < len(mntgrps):
                lpool = [pool, len(mntgrps)]

        if fpool is None:
            fpool = lpool[0]
        return fpool

    def __createMntGrpDevice(self, mntGrpName, timer):
        """ creates mntgrp devices

        :param mntgrpName: measurement group name
        :type mntgrpName: :obj:`str`
        :param timer: master timer name
        :type time: :obj:`str`
        :returns: measurement group full name
        :rtype: :obj:`str`
        """
        mfullname = ""
        amntgrp = self.__backend.getEnv('ActiveMntGrp', self.__macroServerName)
        apool = self.__getActivePool(amntgrp)
        if apool:
            self.__backend.createMntGrp(apool, mntGrpName, timer)
            mfullname = Utils.tostr(PoolUtils.getMntGrpName(
                self.__pools, mntGrpName))
        return mfullname

    def __prepareTimers(self, cnf, ltimers):
        """ prepares timers

        :param cnf: mntgrp configuration
        :type cnf: :obj:`dict` <:obj:`str`, `any`>
        :param ltimers: slave timer list
        :type ltimers: :obj:`list` <:obj:`str`>
        :returns: master timer
        :rtype: :obj:`str`
        """
        mtimers = json.loads(self.__selector["Timer"])
        #   avtimers = PoolUtils.getTimers(self.__pools, self.timerFilters)
        #   mtimers = mtimers or []
        #   mtimers = [tm for tm in mtimers if tm in avtimers]

        timer = mtimers[0] if mtimers else ''
        if self.masterTimer:
            if not timer:
                raise Exception(
                    "Timer or Monitor not defined")
            fullname = PoolUtils.getFullDeviceNames(
                self.__pools, [timer])[timer]
            if not fullname:
                raise Exception(
                    "Timer or Monitor cannot be found amount the servers")
            cnf['monitor'] = fullname
            cnf['timer'] = fullname
        if len(mtimers) > 1:
            ltimers.clear()
            ltimers.update(set(mtimers[1:]))
            if timer in ltimers:
                ltimers.remove(timer)
        return timer

    def __fetchChannels(self, datasources, componentdatasources,
                        dontdisplay, timers, description):
        """ fetches component channels from config server
            and preselect datasources

        :param datasources: datasource list
        :type datasources: :obj:`list` <:obj:`int`>
        :param componentdatasources: component datasources
        :param componentdatasources: component datasource list
        :param dontdisplay: hidden channel list
        :type dontdisplay: :obj:`list` <:obj:`str`>
        :param timers: timers list
        :type timers: :obj:`list` <:obj:`str`>
        :param description: component description
        :type description: [:obj:`dict` <:obj:`str`, :obj:`dict` <:obj:`str`, \
            :obj:`list` <(:obj:`str`, :obj:`str`, :obj:`str`, \
            :obj:`str`, :obj:`list` <:obj:`int`>)> > > ]
        :returns:  (ordered pool channels, snapshot tuple list)
        :rtype: (:obj:`list` <:obj:`str`> ,  \
            :obj:`list` <(:obj:`str` , :obj:`str` )>)
        """
        aliases = []
        initsources = {}

        self.__checkClientRecords(datasources, description)
        if isinstance(datasources, list):
            aliases = list(datasources)
        pchannels = json.loads(self.__selector["OrderedChannels"])
        dsg = json.loads(self.__selector["DataSourceSelection"])
        aliases.extend(
            list(set(pchannels) & set(componentdatasources)))

        describer = Describer(self.__configServer, True)
        for grp in description:
            for cp, dss in grp.items():
                ndcp = cp in dontdisplay
                for ds, params in dss.items():
                    for param in params:
                        if param and len(param) > 2:
                            if param[0] == 'STEP' \
                               and param[1] in ['TANGO', 'CLIENT']:
                                aliases.append(Utils.tostr(ds))
                                dsg[Utils.tostr(ds)] = True
                                if not ndcp and Utils.tostr(ds) in dontdisplay:
                                    dontdisplay.remove(Utils.tostr(ds))
                            elif param[0] in ['FINAL', 'INIT'] and \
                                    param[1] in ['TANGO']:
                                initsources[Utils.tostr(ds)] = \
                                    TangoUtils.getFullAttrName(
                                        param[2], self.__withsynch)

        devices = self.preselectedDataSources()
        if devices:
            sds = describer.dataSources(devices)
            if sds:
                for ds in sds[0].values():
                    if ds.dstype == 'TANGO':
                        initsources[ds.name] = \
                            TangoUtils.getFullAttrName(
                                ds.record, self.__withsynch)
        snapshot = [(initsources[dsname], dsname)
                    for dsname in sorted(initsources.keys())
                    if ('@' not in initsources[dsname] and
                        '()' not in initsources[dsname])]

        for tm in timers:
            if tm in dontdisplay:
                if tm in dsg.keys():
                    dsg[Utils.tostr(tm)] = False

        self.__selector["DataSourceSelection"] = json.dumps(dsg)
        self.__selector["UnplottedComponents"] = json.dumps(
            list(dontdisplay))
        aliases = list(set(aliases))

        for tm in timers:
            if tm not in aliases:
                aliases.append(tm)
                dontdisplay.add(tm)

        pchannels = [ch for ch in pchannels if ch in aliases]
        aliases = sorted(list(set(aliases) - set(pchannels)))
        pchannels.extend(aliases)
        return pchannels, snapshot

    def __prepareMntGrp(self, cnf, timer):
        """ creates mntgrp if does not exists

        :param cnf: mntgrp configuration
        :type cnf: :obj:`dict` <:obj:`str`, `any`>
        :param timer: master timer
        :type timer: :obj:`str`
        :returns: full mntgrp name
        :rtype: :obj:`str`
        """
        mntGrpName = self.__selector["MntGrp"]
        mfullname = Utils.tostr(PoolUtils.getMntGrpName(
            self.__pools, mntGrpName))

        if not mfullname:
            mfullname = self.__createMntGrpDevice(mntGrpName, timer)

        cnf['label'] = mntGrpName
        return mfullname

    @classmethod
    def __findSources(cls, tangods, extangods, exsource):
        """ finds sources of tango datasources

        :param tangods: tango datasources list
                        with elements (name, label, source)
        :type tangods: :obj:`list` < [:obj:`str` , :obj:`str` , :obj:`str` ] >
        :param extangods: tango datasources list
                        with elements
                        (ds name, input source,
                         source without 'tango://')
        :type extangods: :obj:`list` < [:obj:`str` , :obj:`str` , \
               :obj:`str` ] >
        """
        for name, _, initsource in tangods:
            source = initsource if initsource[:8] != 'tango://' \
                else initsource[8:]
            src = source[8:] if source.lower().startswith("tango://") \
                else source
            first, sep, rest = src.partition("/")
            host, port = None, None
            if sep and ":" in first and "/" in rest:
                # the host as in Utils.splitSource, without lower case
                host, port = first.split(":", 1)
                src = rest
            spsource = src.split("/")
            if len(spsource) in [2, 4] and all(spsource) and \
                    ":" not in spsource[0] and (host is None or host):
                # domain/family/member/attribute or alias/attribute
                device = "/".join(spsource[:-1])
                attribute = spsource[-1]
                exsource[source] = [host, port or ("10000" if host else None),
                                    device, attribute]
            extangods.append([name, initsource, source])

    @classmethod
    def __addKnownSources(cls, extangods, sds, existing=None,
                          defaults=None, clients=True):
        """ adds known sources

        Each channel gets the datasource of the first group with a match:
        the selected datasources with the device record, the selected
        TANGO datasources with a client source, the other ones with the
        record, the other ones with a client source.  In a group the last
        datasource is taken.  Without the client sources, i.e. for the
        channels of the measurement group, each datasource is taken for
        one channel only; with them, i.e. for the snapshot and the pool
        motors, sources of the same datasource share it.  The records of
        TANGO datasources are compared in any case, with the short or the
        full host name; the records of the other datasources, e.g. CLIENT
        ones, are compared as they are, with the full and the short host
        name of the channel.

        :param extangods: tango datasources list
                        with elements
                        (ds name, input source,
                         source without 'tango://')
        :type extangods: :obj:`list` < [:obj:`str` , :obj:`str` , \
               :obj:`str` ] >
        :param sds: list of json datasource descriptions
        :type sds: :obj:`list` <:obj:`str`>
        :param existing: selected datasources
        :type existing: :obj:`list` <:obj:`str`>
        :param defaults: default tango hosts ``[(host, port)]`` or
                         a function providing them, of TANGO_HOST for None;
                         looked up only for a source without host
        :type defaults: :obj:`list` < (:obj:`str`, `any`) > or `callable`
        :param clients: datasources found also by their client sources and
                        shared by their sources
        :type clients: :obj:`bool`
        :returns: dictionary with known sources
        :rtype: :obj:`dict` <:obj:`str`, :obj:`str`>
        """
        jds = {}
        if not extangods:
            return jds
        existing = set(existing or [])
        # the records and client sources of TANGO datasources, split once
        # and indexed by their source without host
        candidates = {}
        # the records of other datasources, as they are
        records = {}
        for index, ds in enumerate(sds):
            js = json.loads(ds)
            name = js["dsname"]
            selected = name in existing
            record = js.get("record")
            if js.get("dstype") != "TANGO":
                if record:
                    records.setdefault(record, []).append(
                        (0 if selected else 2, index, None, name))
                continue
            sources = [(record, 0 if selected else 2)]
            if clients:
                sources.extend((cl, 1 if selected else 3)
                               for cl in (js.get("clients") or []))
            for source, group in sources:
                if not source:
                    continue
                split = Utils.splitSource(source)
                candidates.setdefault(split[2], []).append(
                    (group, index, split, name))
        hosts = []

        def defaulthosts():
            if not hosts:
                hosts.append(Utils.defaultHosts(
                    defaults() if callable(defaults) else defaults))
            return hosts[0]

        # all matches, assigned in the order of the groups over all
        # channels, e.g. record matches before client matches, in a group
        # the last datasource
        matches = []
        seen = set()
        for order, (_, initsource, source) in enumerate(extangods):
            if initsource in seen:
                continue
            seen.add(initsource)
            split = Utils.splitSource(source)
            others = records.get(source, []) + \
                records.get(cls.__shortSource(source), [])
            for group, index, dsplit, name in \
                    candidates.get(split[2], []) + others:
                if dsplit is not None:
                    dhosts = defaulthosts() \
                        if (split[0] is None) != (dsplit[0] is None) else []
                    if not Utils.splitSourcesMatch(split, dsplit, dhosts):
                        continue
                matches.append((group, -index, order, initsource, name))
        used = set()
        for _, _, _, initsource, name in sorted(matches):
            if initsource not in jds and (clients or name not in used):
                jds[initsource] = name
                used.add(name)
        return jds

    @classmethod
    def __shortSource(cls, source):
        """ provides the source with the short host name, or without the
        host if its name is already short

        :param source: source without 'tango://'
        :type source: :obj:`str`
        :returns: short source or None for a source without host
        :rtype: :obj:`str`
        """
        first, _, rest = source.partition("/")
        if ":" not in first or rest.count("/") < 2:
            return None
        host, port = first.split(":", 1)
        short = host.split(".")[0]
        return rest if short == host else "%s:%s/%s" % (short, port, rest)

    @classmethod
    def __createXMLSource(cls, name, source, exsource):
        """ creates datasource XML for sources

        :param name: datasource name
        :type name: :obj:`str`
        :param source: datasource source string
        :type source: :obj:`str`
        :param exsource: dictioanry of source attributes \
           with value (host, port, device, attribute)
        :type exsource: :obj:`dict` <:obj:`str` , \
         (:obj:`str` , :obj:`str` , :obj:`str` , :obj:`str` )>
        :returns: xml string
        :rtype :obj:`str`
        """
        host, port, device, attribute = exsource[source]
        df = XMLFile("ds.xml")
        sr = NDSource(df)
        sr.initTango(
            name, device, "attribute", attribute, host, port,
            group='__CLIENT__')
        return df.prettyPrint()

    def __createUnknownSources(self, extangods, exsource, ads, jds,
                               shared=False):
        """ creates datasource XMLs for unknown datasources

        :param extangods: tango datasources list
                        with elements
                        (ds name, input source,
                         source without 'tango://')
        :type extangods: :obj:`list` < [:obj:`str` , :obj:`str` , \
               :obj:`str` ] >
        :param exsource: dictioanry of source attributes \
         with value (host, port, device, attribute)
        :type exsource: :obj:`dict` <:obj:`str` , \
         (:obj:`str` , :obj:`str` , :obj:`str` , :obj:`str` )>
        :param ads: availaible datasources
        :type ads: :obj:`list` <:obj:`str`>
        :param jds: dictionary with of source alias names
        :type jds: :obj:`dict` <:obj:`str` ,  :obj:`str` >
        :param shared: one datasource for the same sources, e.g. with the
                       short and the full host name
        :type shared: :obj:`bool`
        :returns: names of the created datasources
        :rtype: :obj:`list` <:obj:`str`>
        """
        created = []
        sources = []
        for name, initsource, source in extangods:
            if initsource not in jds:
                jds[initsource] = next(
                    (cname for cname, csource in sources
                     if Utils.sourceMatch(source, csource)), None) \
                    if shared else None
                if jds[initsource]:
                    continue
                i = 0
                nname = name
                while nname in ads:
                    i += 1
                    nname = "%s_%s" % (name, i)
                name = nname
                if source in exsource:
                    xml = self.__createXMLSource(name, source, exsource)
                    self.__configServer.xmlstring = Utils.tostr(xml)
                    TangoUtils.command(self.__configServer, "storeDataSource",
                                       Utils.tostr(name))
                    jds[initsource] = name
                    ads.append(name)
                    created.append(name)
                    sources.append((name, source))
        return created

    def createDataSources(self, tangods, dsg=None, clients=True,
                          selected=None):
        """adds known and creates unknown datasources

        :param tangods: tango datasources list
                        with elements (name, label, source)
        :type tangods: :obj:`list` < [:obj:`str` , :obj:`str` , :obj:`str` ] >
        :param dsg: datasource selection dictionary
        :type dsg: :obj:`dict` <:obj:`str`, :obj:`bool` or `None`>
        :param clients: datasources found also by their client sources and
                        shared by their sources
        :type clients: :obj:`bool`
        :param selected: preferred datasources, the selected ones of dsg
                         for None
        :type selected: :obj:`list` <:obj:`str`>
        :returns: dictionary with of source alias names
        :rtype:  :obj:`dict` <:obj:`str` ,  :obj:`str` >
        """
        extangods = []
        exsource = {}
        dsg = dsg or {}
        if selected is None:
            # the selected datasources, not the deselected ones of dsg
            selected = [ds for ds, sel in dsg.items() if sel]

        ads = TangoUtils.command(self.__configServer, "availableDataSources")
        ads = list(ads) if ads else []
        describer = Describer(self.__configServer)
        sds = describer.dataSources(ads)
        self.__setDescriptions(sds)
        self.__findSources(tangods, extangods, exsource)
        jds = self.__addKnownSources(
            extangods, sds, selected, None, clients)
        self.__createdDataSources = self.__createUnknownSources(
            extangods, exsource, ads, jds, clients)
        return jds

    def __setDescriptions(self, sds):
        """ keeps the descriptions of the datasources

        :param sds: list of json datasource descriptions
        :type sds: :obj:`list` <:obj:`str`>
        """
        self.__lastDescriptions = {}
        for ds in sds:
            js = json.loads(ds)
            self.__lastDescriptions[js["dsname"]] = js

    def knownDataSources(self, tangods):
        """ finds the existing datasources of sources without creating
        new ones

        :param tangods: tango datasources list
                        with elements (name, label, source)
        :type tangods: :obj:`list` < [:obj:`str` , :obj:`str` , :obj:`str` ] >
        :returns: dictionary with of source alias names
        :rtype:  :obj:`dict` <:obj:`str` ,  :obj:`str` >
        """
        extangods = []
        exsource = {}
        ads = TangoUtils.command(self.__configServer, "availableDataSources")
        ads = list(ads) if ads else []
        sds = Describer(self.__configServer).dataSources(ads)
        self.__setDescriptions(sds)
        self.__findSources(tangods, extangods, exsource)
        return self.__addKnownSources(extangods, sds, [], None)

    def __addDevice(self, device, dontdisplay, cnf,
                    timer, index, fullnames=None, sources=None,
                    synchronizer=None, synchronization=None,
                    valuerefenabled=None,
                    valuerefpattern=None,
                    conditioning=u'',
                    instrument=None,
                    normalization=0, output=True,
                    nexus_path=u'', data_units=u'', plot_type=None
                    ):
        """ adds device into configuration dictionary

        :param device: device alias
        :type device: :obj:`str`
        :param dontdisplay: list of devices component for display
        :type dontdisplay: :obj:`list` <:obj:`str`>
        :param cnf: mntgrp configuration dictionary
        :type cnf: :obj:`dict` <:obj:`str`, `any`>
        :param timer: device timer
        :type timer: :obj:`str`
        :param index: device index
        :type index: :obj:`int`
        :param fullnames: dictionary with full names
        :type fullnames: :obj:`dict` <:obj:`str`, :obj:`str`>
        :param sources: dictionary with source names
        :type sources: :obj:`dict` <:obj:`str`, :obj:`str`>
        :param synchronizer: name of trigger or gate device
        :type synchronizer: :obj:`str`
        :param synchronization: trigger:0 or gate:1
        :type synchronization: :obj:`int`
        :param valuerefenabled: value ref enabled
        :type valuerefenabled: :obj:`bool`
        :param valuerefpattern: value ref pattern
        :type valuerefpattern: :obj:`str`
        :param conditioning: conditioning
        :type conditioning: :obj:`str`
        :param instrument: instrument
        :type instrument: :obj:`str`
        :param normalization: normalization
        :type normalization: :obj:`str`
        :param output: output
        :type output: :obj:`str`
        :param nexus_path: nexus path
        :type nexus_path: :obj:`str`
        :param data_units: data units, units of the attribute if empty
        :type data_units: :obj:`str`
        :param plot_type: plot type, i.e. Spectrum (1) or Image (2),
                          the default one of the shape if None
        :type plot_type: :obj:`int`
        :returns: next device index
        :rtype: :obj:`int`
        """
        if not fullnames:
            fullnames = PoolUtils.getFullDeviceNames(
                self.__pools, [device, timer])

        ctrls = PoolUtils.getDeviceControllers(self.__pools, [device])
        ctrl = ctrls[device] if ctrls and device in ctrls.keys() else ""
        timers = PoolUtils.getFullDeviceNames(self.__pools, [timer])
        fulltimer = fullnames[timer] \
            if timers and timer in fullnames.keys() else ""
        if ctrl:
            self.__addController(cnf, ctrl, fulltimer)
            fullname = fullnames[device] \
                if fullnames and device in fullnames.keys() else ""
            source = sources[device] \
                if sources and device in sources.keys() else ""
            index = self.__addChannel(cnf, ctrl, device, fullname,
                                      dontdisplay, index, source,
                                      valuerefenabled,
                                      valuerefpattern,
                                      conditioning,
                                      instrument,
                                      normalization, output,
                                      nexus_path, data_units, plot_type
                                      )
        else:
            describer = Describer(self.__configServer)
            sds = describer.dataSources([device])
            if sds:
                js = json.loads(sds[0])
                if js["dstype"] == 'TANGO':
                    ctrl = "__tango__"
                    self.__addController(cnf, ctrl, fulltimer)
                    index = self.__addTangoChannel(
                        cnf, ctrl, device, Utils.tostr(js["record"]),
                        dontdisplay, index, nexus_path, data_units,
                        plot_type)
        synchronization = synchronization or None
        synchronizer = synchronizer or None
        if synchronization is not None:
            cnf['controllers'][ctrl][u'synchronization'] = \
                int(synchronization)
        if synchronizer is not None and ctrl not in ['__tango__']:
            cnf['controllers'][ctrl][u'synchronizer'] = synchronizer
        return index

    def __addController(self, cnf, ctrl, fulltimer):
        """ adds controller into mntgrp configuration dictionary

        :param cnf: mntgrp configuration dictionary
        :type cnf: :obj:`dict` <:obj:`str`, `any`>
        :param ctrl: controller device name
        :type ctrl: :obj:`str`
        :param fulltimer: full timer name
        :rtype: :obj:`str`
        """
        if not self.__withsynch:
            self.__addController1(cnf, ctrl, fulltimer)
        else:
            self.__addController2(cnf, ctrl, fulltimer)

    @classmethod
    def __addController1(cls, cnf, ctrl, fulltimer):
        """ adds controller into mntgrp configuration dictionary

        :param cnf: mntgrp configuration dictionary
        :type cnf: :obj:`dict` <:obj:`str`, `any`>
        :param ctrl: controller device name
        :type ctrl: :obj:`str`
        :param fulltimer: full timer name
        :rtype: :obj:`str`
        """
        if 'controllers' not in cnf.keys():
            cnf['controllers'] = {}
        if ctrl not in cnf['controllers'].keys():
            cnf['controllers'][ctrl] = {}
            cnf['controllers'][ctrl]['units'] = {}
            cnf['controllers'][ctrl]['units']['0'] = {}
            cnf['controllers'][ctrl]['units']['0'][
                u'channels'] = {}
            cnf['controllers'][ctrl]['units']['0']['id'] = 0
            cnf['controllers'][ctrl]['units']['0'][
                u'monitor'] = fulltimer
            cnf['controllers'][ctrl]['units']['0'][
                u'timer'] = fulltimer
            cnf['controllers'][ctrl]['units']['0'][
                u'trigger_type'] = 0

    @classmethod
    def __addController2(cls, cnf, ctrl, fulltimer):
        """ adds controller into mntgrp configuration dictionary

        :param cnf: mntgrp configuration dictionary
        :type cnf: :obj:`dict` <:obj:`str`, `any`>
        :param ctrl: controller device name
        :type ctrl: :obj:`str`
        :param fulltimer: full timer name
        :rtype: :obj:`str`
        """
        if 'controllers' not in cnf.keys():
            cnf['controllers'] = {}
        if ctrl not in cnf['controllers'].keys():
            cnf['controllers'][ctrl] = {}
            cnf['controllers'][ctrl][u'channels'] = {}
            # 0 old trigger_type
            cnf['controllers'][ctrl][u'synchronization'] = 0
            if ctrl not in ['__tango__']:
                cnf['controllers'][ctrl][u'monitor'] = fulltimer
                cnf['controllers'][ctrl][u'timer'] = fulltimer
                cnf['controllers'][ctrl][u'synchronizer'] = 'software'

    @classmethod
    def __addChannel(cls, cnf, ctrl, device, fullname, dontdisplay, index,
                     source, valuerefenabled=None, valuerefpattern=None,
                     conditioning=u'',
                     instrument=None,
                     normalization=0, output=True,
                     nexus_path=u'', data_units=u'', plot_type=None
                     ):
        """ adds channel into mngrp configuration dictionary

        :param cnf: mntgrp configuration dictionary
        :type cnf: :obj:`dict` <:obj:`str`, `any`>
        :param ctrl: controller device name
        :type ctrl: :obj:`str`
        :param device: alias device name
        :type device: :obj:`str`
        :param fullname: full device name
        :type fullname: :obj:`str`
        :param dontdisplay: hidden channels
        :type dontdisplay: :obj:`list` <:obj:`str`>
        :param index: channel index
        :type index: :obj:`int`
        :param source: channel source
        :type source: :obj:`str`
        :param valuerefenabled: value ref enabled
        :type valuerefenabled: :obj:`bool`
        :param valuerefenabled: value rrf pattern
        :type valuerefpattern: :obj:`str`
        :param conditioning: conditioning
        :type conditioning: :obj:`str`
        :param instrument: instrument
        :type instrument: :obj:`str`
        :param normalization: normalization
        :type normalization: :obj:`str`
        :param output: output
        :type output: :obj:`str`
        :param nexus_path: nexus path
        :type nexus_path: :obj:`str`
        :param data_units: data units, units of the attribute if empty
        :type data_units: :obj:`str`
        :param plot_type: plot type, i.e. Spectrum (1) or Image (2),
                          the default one of the shape if None
        :type plot_type: :obj:`int`
        :returns: next index
        :rtype: :obj:`int`
        """
        if 'units' in cnf['controllers'][ctrl].keys():
            ctrlChannels = cnf['controllers'][ctrl]['units']['0'][
                u'channels']
        else:
            ctrlChannels = cnf['controllers'][ctrl][u'channels']
        if fullname not in ctrlChannels.keys():
            dsource = source.encode() or PoolUtils.getSource(fullname)
            if not dsource:
                dsource = '%s/%s' % (fullname.encode(), 'Value')
            shp, dt, ut = TangoUtils.getShapeTypeUnit(dsource)
            dct = {}
            dct['_controller_name'] = Utils.tostr(ctrl)
            dct['_unit_id'] = u'0'
            dct['conditioning'] = conditioning
            dct['data_type'] = dt
            dct['data_units'] = data_units or ut
            dct['enabled'] = True
            dct['full_name'] = fullname
            dct['index'] = index
            index += 1
            dct['instrument'] = instrument
            dct['label'] = Utils.tostr(device)
            dct['name'] = Utils.tostr(device)
            dct['nexus_path'] = nexus_path or u''
            dct['normalization'] = normalization
            dct['output'] = output
            dct['shape'] = shp

            dct['plot_type'], dct['plot_axes'], dct['ndim'] = \
                cls.plotSettings(
                    dct['shape'], device in dontdisplay, plot_type)

            if valuerefenabled is not None:
                dct['value_ref_enabled'] = valuerefenabled
                # print("SET R", Utils.tostr(device), valuerefenabled)
            if valuerefpattern is not None:
                dct['value_ref_pattern'] = valuerefpattern
                # print("SET R", Utils.tostr(device), valuerefpattern)
            dct['source'] = Utils.tostr(dsource)
            ctrlChannels[fullname] = dct

        return index

    @classmethod
    def __addTangoChannel(cls, cnf, ctrl, device, record, dontdisplay, index,
                          nexus_path=u'', data_units=u'', plot_type=None):
        """ adds tango channel into mntgrp configuration dictionary

        :param cnf: mntgrp configuration dictionary
        :type cnf: :obj:`dict` <:obj:`str`, `any`>
        :param ctrl: controller device name
        :type ctrl: :obj:`str`
        :param device: alias device name
        :type device: :obj:`str`
        :param record: tango channel sources
        :type record: :obj:`str`
        :param dontdisplay: hidden channels
        :type dontdisplay: :obj:`list` <:obj:`str`>
        :param index: channel index
        :type index: :obj:`int`
        :param nexus_path: nexus path
        :type nexus_path: :obj:`str`
        :param data_units: data units, units of the attribute if empty
        :type data_units: :obj:`str`
        :param plot_type: plot type, i.e. Spectrum (1) or Image (2),
                          the default one of the shape if None
        :type plot_type: :obj:`int`
        :returns: next index
        :rtype: :obj:`int`
        """

        if 'units' in cnf['controllers'][ctrl].keys():
            ctrlChannels = cnf['controllers'][ctrl]['units']['0'][
                u'channels']
        else:
            ctrlChannels = cnf['controllers'][ctrl][u'channels']
        fullname = "tango://%s" % record
        srecord = record.split("/")
        if srecord and len(srecord) > 1 and ":" in srecord[0]:
            label = "/".join(srecord[1:])
        else:
            label = record
        if fullname not in ctrlChannels.keys():
            source = record
            shp, dt, ut = TangoUtils.getShapeTypeUnit(source)
            dct = {}
            dct['_controller_name'] = Utils.tostr(ctrl)
            dct['_unit_id'] = u'0'
            dct['conditioning'] = u''
            dct['data_type'] = dt
            dct['data_units'] = data_units or ut
            dct['enabled'] = True
            dct['full_name'] = fullname
            dct['index'] = index
            index += 1
            dct['instrument'] = None
            dct['label'] = Utils.tostr(label)
            dct['name'] = Utils.tostr(device)
            dct['nexus_path'] = nexus_path or u''
            dct['normalization'] = 0
            dct['output'] = True
            dct['shape'] = shp

            dct['plot_type'], dct['plot_axes'], dct['ndim'] = \
                cls.plotSettings(
                    dct['shape'], device in dontdisplay, plot_type)

            dct['source'] = Utils.tostr(source)
            ctrlChannels[fullname] = dct

        return index
